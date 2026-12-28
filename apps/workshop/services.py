from datetime import timedelta

from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from apps.catalog.models import StockMovement
from apps.catalog.services import move_stock
from apps.core.models import Company, Notification, User
from apps.core.services import BusinessError, notify_customer, notify_team
from apps.equipment.models import Equipment, EquipmentEvent
from apps.equipment.services import add_event, complete_task

from .models import Quote, ServiceLine, ServiceOrder, ServiceTask, StatusLog

S = ServiceOrder.Status

CUSTOMER_MESSAGES = {
    S.RECEIVED: "Recibimos tu equipo en el taller. Te avisamos ante cada novedad.",
    S.REPAIRING: "Empezamos a trabajar en tu equipo.",
    S.WAIT_PARTS: "Estamos esperando un repuesto para continuar con el trabajo.",
    S.READY: "Tu equipo está listo para entregar. Coordinamos el retiro o el envío.",
    S.DELIVERED: "Entregamos tu equipo. El informe del trabajo queda disponible en tu cuenta.",
    S.CANCELLED: "La orden de servicio fue cancelada.",
}


def panel_url(order):
    return reverse("panel:service_detail", args=[order.pk])


def lock_open(order):
    fresh = ServiceOrder.objects.select_for_update().get(pk=order.pk)
    if fresh.is_closed:
        raise BusinessError(f"La orden {fresh.number} está cerrada y no admite cambios.")
    return fresh


def refresh_equipment_status(equipment):
    """El estado del equipo se deduce de sus órdenes abiertas y de su propietario."""
    if equipment.status == Equipment.Status.RETIRED:
        return
    if equipment.service_orders.exclude(status__in=[*ServiceOrder.CLOSED, S.REQUESTED]).exists():
        status = Equipment.Status.WORKSHOP
    elif equipment.customer_id or not equipment.product_id:
        status = Equipment.Status.OPERATIONAL
    elif equipment.order_line_id:
        status = Equipment.Status.RESERVED
    else:
        status = Equipment.Status.AVAILABLE
    if equipment.status != status:
        equipment.status = status
        equipment.save(update_fields=["status"])


def add_due_tasks(order):
    """Carga en la orden las tareas vencidas o próximas; si no hay, todas las del plan."""
    schedules = list(order.equipment.schedules.select_related("task"))
    due = [s for s in schedules if s.state != "al_dia"] or schedules
    ServiceTask.objects.bulk_create(
        ServiceTask(order=order, schedule=s, name=s.task.name, instructions=s.task.instructions) for s in due
    )


@transaction.atomic
def create_order(order, user=None, status=S.RECEIVED):
    """Guarda una orden nueva (instancia sin persistir) y deja todo registrado."""
    if order.equipment.status == Equipment.Status.RETIRED:
        raise BusinessError("El equipo está dado de baja.")
    order.customer = order.equipment.customer
    order.status = status
    order.save()
    StatusLog.objects.create(order=order, status=status, user=user)
    if order.kind == ServiceOrder.Kind.PREVENTIVE:
        add_due_tasks(order)
    add_event(
        order.equipment, EquipmentEvent.Kind.SERVICE, f"{order.number}: {order.get_kind_display()} · "
        f"{order.get_status_display()}", order.reported_issue, user, order,
    )
    refresh_equipment_status(order.equipment)
    if status == S.REQUESTED:
        notify_team(
            f"Nuevo pedido de service: {order.customer}", f"{order.equipment}\n{order.reported_issue}",
            panel_url(order), roles=(User.Role.ADMIN, User.Role.SALES, User.Role.TECH),
        )
    else:
        _tell_customer(order)
    return order


@transaction.atomic
def receive_equipment(order, user):
    """Ingreso al taller. Si el cliente ya había pedido el service, continúa esa orden."""
    equipment = Equipment.objects.select_for_update().get(pk=order.equipment.pk)
    current = equipment.service_orders.exclude(status__in=ServiceOrder.CLOSED).order_by("id").first()
    if current is None:
        return create_order(order, user)
    if current.status != S.REQUESTED:
        raise BusinessError(f"El equipo ya tiene la orden {current.number} abierta. Seguí el trabajo en esa orden.")
    if order.reported_issue.strip() != current.reported_issue.strip():
        current.reported_issue += f"\n\nAl ingreso: {order.reported_issue}"
    current.accessories = order.accessories or current.accessories
    current.priority, current.technician = order.priority, current.technician or order.technician
    current.save()
    return change_status(current, S.RECEIVED, user)


def _tell_customer(order, note=""):
    message = CUSTOMER_MESSAGES.get(order.status)
    if message:
        notify_customer(
            order.customer, f"{order.number}: {order.get_status_display()}",
            f"{order.equipment.code} · {order.equipment.name}\n\n{message}" + (f"\n\n{note}" if note else ""),
            reverse("portal_service_detail", args=[order.pk]), "Ver la orden",
        )


@transaction.atomic
def change_status(order, status, user=None, note="", notify=True):
    order = lock_open(order)
    if status == order.status:
        raise BusinessError("La orden ya está en ese estado.")
    if status == S.REQUESTED:
        raise BusinessError("Una orden ingresada no puede volver a «Solicitada».")
    if status in (S.READY, S.DELIVERED) and not order.work_done.strip():
        raise BusinessError("Completá «Trabajo realizado» antes de marcar la orden como lista o entregada.")
    if status == S.CANCELLED and order.lines.filter(product__isnull=False).exists():
        raise BusinessError("La orden tiene repuestos cargados. Quitalos para devolverlos al stock y luego cancelá.")
    order.status = status
    if status in ServiceOrder.CLOSED:
        order.closed_at = timezone.now()
    if status == S.DELIVERED:
        if order.kind in (ServiceOrder.Kind.REPAIR, ServiceOrder.Kind.WARRANTY):
            order.warranty_until = timezone.localdate() + timedelta(days=Company.get().repair_warranty_days)
        done = list(order.tasks.filter(done=True).select_related("schedule__task"))
        for task in done:
            if task.schedule:
                complete_task(task.schedule)
        if done:
            add_event(
                order.equipment, EquipmentEvent.Kind.MAINTENANCE, "Mantenimiento realizado",
                "\n".join(f"• {t.name}" for t in done), user, order,
            )
    order.save()
    StatusLog.objects.create(order=order, status=status, note=note[:250], user=user)
    add_event(
        order.equipment, EquipmentEvent.Kind.SERVICE, f"{order.number}: {order.get_status_display()}",
        order.work_done if status == S.DELIVERED else note, user, order,
    )
    refresh_equipment_status(order.equipment)
    if notify:
        _tell_customer(order, note)
    return order


@transaction.atomic
def add_line(order, line, user=None):
    order = lock_open(order)
    line.order = order
    if line.product:
        line.kind = ServiceLine.Kind.PART
        move_stock(line.product, -line.quantity, StockMovement.Reason.SERVICE, order.number, user)
    line.save()
    return line


@transaction.atomic
def remove_line(line, user=None):
    lock_open(line.order)
    if line.product:
        move_stock(
            line.product, line.quantity, StockMovement.Reason.RETURN, f"{line.order.number} (repuesto quitado)", user
        )
    line.delete()


# --- Presupuestos ---------------------------------------------------------


@transaction.atomic
def send_quote(quote, user=None):
    quote = Quote.objects.select_for_update().get(pk=quote.pk)
    if quote.status not in (Quote.Status.DRAFT, Quote.Status.SENT):
        raise BusinessError("Sólo se pueden enviar presupuestos en borrador o ya enviados.")
    if not quote.lines.exists():
        raise BusinessError("Agregá al menos un renglón antes de enviar el presupuesto.")
    if quote.expired:
        raise BusinessError("La fecha de validez ya pasó. Actualizala antes de enviar.")
    quote.status, quote.sent_at = Quote.Status.SENT, timezone.now()
    quote.save()
    order = quote.service_order
    if order and order.status in (S.REQUESTED, S.RECEIVED, S.DIAGNOSIS):
        change_status(order, S.WAIT_APPROVAL, user, f"Presupuesto {quote.number} enviado", notify=False)
    notify_customer(
        quote.customer, f"Presupuesto {quote.number}: {quote.title}",
        f"Te enviamos el presupuesto {quote.number}, válido hasta el {quote.valid_until:%d/%m/%Y}.\n"
        "Podés verlo, descargarlo y aprobarlo en línea.",
        quote.get_absolute_url(), "Ver presupuesto",
    )
    return quote


@transaction.atomic
def answer_quote(quote, approve, name, note=""):
    quote = Quote.objects.select_for_update().get(pk=quote.pk)
    if not quote.can_answer:
        raise BusinessError("Este presupuesto ya fue respondido o está vencido.")
    quote.status = Quote.Status.APPROVED if approve else Quote.Status.REJECTED
    quote.answered_at, quote.answered_by, quote.answer_note = timezone.now(), name[:160], note
    quote.save()
    order = quote.service_order
    if approve and order and order.status in (S.REQUESTED, S.RECEIVED, S.DIAGNOSIS, S.WAIT_APPROVAL):
        change_status(order, S.APPROVED, note=f"Presupuesto {quote.number} aprobado por {name}", notify=False)
    word = "aprobado" if approve else "rechazado"
    notify_team(
        f"Presupuesto {quote.number} {word}", f"{quote.customer} · respondió {name}\n{note}".strip(),
        reverse("panel:quote_detail", args=[quote.pk]),
    )
    tech = order.technician if order else None
    if tech and tech.is_active and tech.role == User.Role.TECH:  # sin importes: no accede al presupuesto
        Notification.objects.create(
            user=tech, title=f"{order.number}: el cliente {'aprobó' if approve else 'rechazó'} el presupuesto",
            body=str(order.equipment), url=panel_url(order),
        )
    return quote


@transaction.atomic
def import_quote_lines(quote, user=None):
    """Pasa los renglones aprobados a la orden, descontando los repuestos del stock."""
    quote = Quote.objects.select_for_update().get(pk=quote.pk)
    if not quote.service_order or quote.status != Quote.Status.APPROVED:
        raise BusinessError("El presupuesto debe estar aprobado y asociado a una orden de servicio.")
    if quote.imported:
        raise BusinessError("Los renglones de este presupuesto ya se cargaron en la orden.")
    for line in quote.lines.select_related("product"):
        add_line(
            quote.service_order,
            ServiceLine(
                product=line.product, description=line.description, quantity=line.quantity,
                unit_price=line.unit_price, vat_rate=line.vat_rate,
            ),
            user,
        )
    quote.imported = True
    quote.save(update_fields=["imported"])


def expire_quotes():
    return Quote.objects.filter(status=Quote.Status.SENT, valid_until__lt=timezone.localdate()).update(
        status=Quote.Status.EXPIRED
    )
