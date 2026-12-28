import calendar
from decimal import Decimal

from django.db import transaction
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from apps.catalog.models import StockMovement
from apps.catalog.services import move_stock
from apps.core.models import Company, User
from apps.core.services import BusinessError, notify_customer, notify_team
from apps.core.templatetags.fmt import money
from apps.equipment.models import Equipment, EquipmentEvent
from apps.equipment.services import add_event, sync_schedules
from apps.workshop.models import Quote, ServiceOrder

from .models import Order, OrderLine, Payment

S = Order.Status


def add_months(date, months):
    index = date.month - 1 + months
    year, month = date.year + index // 12, index % 12 + 1
    return date.replace(year=year, month=month, day=min(date.day, calendar.monthrange(year, month)[1]))


def lock(order):
    return Order.objects.select_for_update().get(pk=order.pk)


def _allocate(line, user):
    """Reserva existencias: unidades identificadas o cantidad a granel."""
    product = line.product
    if product is None:
        return
    if not product.serialized:
        move_stock(product, -line.quantity, StockMovement.Reason.SALE, line.order.number, user)
        return
    if line.quantity != line.quantity.to_integral_value():
        raise BusinessError(f"{product.name} se vende por unidad entera.")
    wanted = int(line.quantity)
    units = list(
        Equipment.objects.select_for_update(skip_locked=True, of=("self",))
        .filter(product=product, customer=None, status=Equipment.Status.AVAILABLE).order_by("id")[:wanted]
    )
    if len(units) < wanted:
        raise BusinessError(f"No hay unidades suficientes de {product.name}: quedan {len(units)}.")
    for unit in units:
        unit.status, unit.order_line = Equipment.Status.RESERVED, line
        unit.save(update_fields=["status", "order_line"])
        add_event(
            unit, EquipmentEvent.Kind.SALE, f"Reservado para {line.order.number}", user=user, visible=False
        )


def _place(order, lines, user):
    if not lines:
        raise BusinessError("El pedido no tiene productos.")
    order.save()
    # Orden fijo de bloqueo para que dos compras simultáneas no se traben entre sí
    for line in sorted(lines, key=lambda item: item.product_id or 0):
        line.order = order
        line.save()
        _allocate(line, user)
    notify_team(
        f"Nuevo pedido {order.number}", f"{order.customer} · {money(order.total)}",
        reverse("panel:order_detail", args=[order.pk]),
    )
    bank = Company.get().bank_details
    payment = (
        f"\n\nDatos para la transferencia:\n{bank}"
        if order.payment_method == Order.PaymentMethod.TRANSFER and bank else ""
    )
    notify_customer(
        order.customer, f"Recibimos tu pedido {order.number}",
        f"Total: {money(order.total)} (IVA incluido).{payment}",
        reverse("portal_order_detail", args=[order.pk]), "Ver el pedido",
    )
    return order


@transaction.atomic
def place_cart_order(order, items, user):
    """`items`: pares (producto, cantidad). Los precios se toman del catálogo."""
    lines = []
    for product, quantity in items:
        if product.price is None:
            raise BusinessError(f"{product.name} no tiene precio publicado: pedinos una cotización.")
        lines.append(
            OrderLine(
                product=product, description=product.name, quantity=Decimal(quantity),
                unit_price=product.price, vat_rate=product.vat_rate,
            )
        )
    return _place(order, lines, user)


@transaction.atomic
def order_from_quote(quote, user):
    quote = Quote.objects.select_for_update().get(pk=quote.pk)
    if quote.status != Quote.Status.APPROVED or quote.service_order_id:
        raise BusinessError("Sólo se convierten en pedido los presupuestos de venta aprobados.")
    if Order.objects.filter(quote=quote).exists():
        raise BusinessError("Este presupuesto ya tiene un pedido.")
    order = Order(
        customer=quote.customer, user=user, quote=quote, payment_method=Order.PaymentMethod.AGREE,
        shipping_address=quote.customer.full_address, contact_phone=quote.customer.phone,
        notes=f"Generado desde el presupuesto {quote.number}",
    )
    lines = [
        OrderLine(
            product=line.product, description=line.description, quantity=line.quantity,
            unit_price=line.unit_price, vat_rate=line.vat_rate,
        )
        for line in quote.lines.select_related("product")
    ]
    return _place(order, lines, user)


def _transfer_units(order, user):
    """Al entregar, cada unidad pasa al cliente con garantía y plan propios."""
    today = timezone.localdate()
    units = Equipment.objects.filter(order_line__order=order).select_related("product").select_for_update(of=("self",))
    for unit in units:
        unit.customer = order.customer
        if unit.status == Equipment.Status.RESERVED:
            unit.status = Equipment.Status.OPERATIONAL
        unit.acquired_on = today
        if unit.product:
            unit.warranty_until = add_months(today, unit.product.warranty_months)
            unit.maintenance_plan = unit.maintenance_plan or unit.product.maintenance_plan
        unit.save()
        unit.schedules.all().delete()  # el plan empieza a correr desde la entrega
        sync_schedules(unit)
        add_event(
            unit, EquipmentEvent.Kind.SALE, f"Entregado a {order.customer}",
            f"Pedido {order.number}", user,
        )


@transaction.atomic
def set_status(order, status, user=None):
    order = lock(order)
    if not order.is_open:
        raise BusinessError(f"El pedido {order.number} ya está cerrado.")
    if status == order.status:
        return order
    if status == S.CANCELLED:
        return _cancel(order, user)
    if order.status == S.SHIPPED and status != S.DELIVERED:
        raise BusinessError("El pedido ya fue despachado.")
    order.status = status
    order.save(update_fields=["status"])
    if status == S.DELIVERED:
        _transfer_units(order, user)
    if status != S.PENDING:
        notify_customer(
            order.customer, f"Pedido {order.number}: {order.get_status_display()}",
            "Actualizamos el estado de tu pedido.",
            reverse("portal_order_detail", args=[order.pk]), "Ver el pedido",
        )
    return order


def _cancel(order, user):
    if not order.can_cancel:
        raise BusinessError("Un pedido despachado no se puede cancelar.")
    if order.shipments.exclude(status="preparacion").exists():
        raise BusinessError("El pedido tiene envíos en curso.")
    for line in order.lines.select_related("product"):
        if line.product and line.product.serialized:
            for unit in line.units.all():
                unit.order_line = None
                if unit.status == Equipment.Status.RESERVED:
                    unit.status = Equipment.Status.AVAILABLE
                unit.save(update_fields=["order_line", "status"])
                add_event(unit, EquipmentEvent.Kind.SALE, f"Reserva liberada ({order.number})", user=user, visible=False)
        elif line.product:
            move_stock(
                line.product, line.quantity, StockMovement.Reason.RETURN, f"{order.number} cancelado", user
            )
    order.status = S.CANCELLED
    order.save(update_fields=["status"])
    notify_customer(
        order.customer, f"Pedido {order.number} cancelado", "El pedido fue cancelado.",
        reverse("portal_order_detail", args=[order.pk]), "Ver el pedido",
    )
    return order


@transaction.atomic
def add_charge(order, line):
    """Cargo adicional sin producto, por ejemplo el flete."""
    order = lock(order)
    if not order.can_cancel:
        raise BusinessError("El pedido ya no admite cargos.")
    line.order = order
    line.save()


@transaction.atomic
def register_payment(target, payment, user):
    """`target` es un pedido o una orden de servicio."""
    target = type(target).objects.select_for_update().get(pk=target.pk)
    if target.status in ("cancelado", "cancelada"):
        raise BusinessError("No se pueden registrar pagos en un documento cancelado.")
    if payment.amount > target.balance:
        raise BusinessError(f"El importe supera el saldo pendiente ({money(target.balance)}).")
    payment.user = user
    if isinstance(target, ServiceOrder):
        payment.service_order = target
    else:
        payment.order = target
    payment.save()
    if isinstance(target, Order) and target.status == S.PENDING and lock(target).balance <= 0:
        set_status(target, S.CONFIRMED, user)
    return payment


@transaction.atomic
def register_online_payment(target, external_id, collected):
    """Lleva lo registrado de una operación a `collected`. Idempotente.

    A diferencia de un pago manual no se rechaza nunca: el dinero ya se movió, así que
    lo que no cierra se registra igual y se avisa al equipo.
    """
    target = type(target).objects.select_for_update().get(pk=target.pk)
    recorded = sum((p.amount for p in target.payments.filter(external_id=external_id)), Decimal(0))
    change = collected - recorded
    if change == 0:
        return
    is_order = isinstance(target, Order)
    Payment.objects.create(
        order=target if is_order else None, service_order=None if is_order else target,
        amount=change, method=Payment.Method.ONLINE, external_id=external_id,
        reference=f"{'Operación' if change > 0 else 'Devolución de'} {external_id}",
    )
    fresh = lock(target) if is_order else target
    if change < 0:
        title = f"Devolución o contracargo en {target.number}"
    elif target.status in ("cancelado", "cancelada"):
        title = f"Pago recibido en {target.number}, que está cancelado"
    elif fresh.balance < 0:
        title = f"Pago de más en {target.number}"
    else:
        title = f"Pago recibido: {target.number}"
    notify_team(
        title, f"{target.customer} · Mercado Pago {external_id} · {money(change)}\nSaldo: {money(fresh.balance)}",
        reverse("panel:order_detail" if is_order else "panel:service_detail", args=[target.pk]),
        roles=(User.Role.ADMIN, User.Role.SALES, User.Role.ACCOUNTING),
    )
    if is_order and target.status == S.PENDING and fresh.balance <= 0:
        set_status(target, S.CONFIRMED)


@transaction.atomic
def register_invoice(target, invoice, user):
    target = type(target).objects.select_for_update().get(pk=target.pk)
    if invoice.is_credit:
        if invoice.amount > target.invoiced:
            raise BusinessError(f"La nota de crédito supera lo facturado ({money(target.invoiced)}).")
    elif target.status in ("cancelado", "cancelada"):
        raise BusinessError("No se puede facturar un documento cancelado.")
    elif invoice.amount > target.uninvoiced:
        raise BusinessError(f"El importe supera lo pendiente de facturar ({money(target.uninvoiced)}).")
    invoice.user = user
    if isinstance(target, ServiceOrder):
        invoice.service_order = target
    else:
        invoice.order = target
    invoice.save()


def billable_documents(term=""):
    """Pedidos y órdenes de clientes que generan un cobro, del más nuevo al más viejo."""
    orders = Order.objects.exclude(status=S.CANCELLED)
    services = ServiceOrder.objects.filter(
        customer__isnull=False, status__in=[ServiceOrder.Status.READY, ServiceOrder.Status.DELIVERED]
    )
    documents = []
    for qs in (orders, services):
        if term:
            qs = qs.filter(Q(number__icontains=term) | Q(customer__name__icontains=term)
                           | Q(customer__cuit__icontains=term) | Q(invoices__number__icontains=term)).distinct()
        documents += qs.select_related("customer").prefetch_related("lines", "payments", "invoices")
    return sorted((d for d in documents if d.total), key=lambda d: d.created_at, reverse=True)
