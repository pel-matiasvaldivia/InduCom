from django.db import transaction

from apps.core.services import BusinessError, notify_customer
from apps.equipment.models import EquipmentEvent
from apps.equipment.services import add_event as add_equipment_event
from apps.sales.models import Order
from apps.sales.services import set_status
from apps.workshop.models import ServiceOrder
from apps.workshop.services import change_status

from .models import Shipment, ShipmentEvent

S = Shipment.Status


@transaction.atomic
def create_shipment(shipment, user=None):
    if shipment.order and shipment.order.status == Order.Status.CANCELLED:
        raise BusinessError("El pedido está cancelado.")
    shipment.save()
    ShipmentEvent.objects.create(shipment=shipment, status=S.PREPARING, user=user)
    return shipment


@transaction.atomic
def add_event(shipment, status, place="", note="", user=None):
    """Registra un hito y propaga el avance al pedido, la orden y los equipos."""
    shipment = Shipment.objects.select_for_update(of=("self",)).get(pk=shipment.pk)
    if shipment.status == S.DELIVERED:
        raise BusinessError(f"El envío {shipment.number} ya fue entregado.")
    shipment.status = status
    shipment.save(update_fields=["status"])
    event = ShipmentEvent.objects.create(shipment=shipment, status=status, place=place, note=note, user=user)

    detail = " · ".join(x for x in (place, note) if x)
    label = shipment.get_status_display()
    for equipment in shipment.equipment:
        add_equipment_event(equipment, EquipmentEvent.Kind.SHIPMENT, f"Envío {shipment.number}: {label}", detail, user)
    if shipment.direction == Shipment.Direction.OUT:
        _advance_order(shipment, user)
    _advance_service(shipment, user)
    notify_customer(
        shipment.customer, f"Envío {shipment.number}: {label}",
        detail or "Actualizamos el estado de tu envío.", shipment.get_absolute_url(), "Seguir el envío",
    )
    return event


def _advance_order(shipment, user):
    order = shipment.order
    if not order or not order.is_open:
        return
    if shipment.status == S.DELIVERED:
        pending = order.shipments.filter(direction=Shipment.Direction.OUT).exclude(status=S.DELIVERED)
        if not pending.exists():
            set_status(order, Order.Status.DELIVERED, user)
    elif shipment.status in (S.DISPATCHED, S.TRANSIT) and order.status != Order.Status.SHIPPED:
        set_status(order, Order.Status.SHIPPED, user)


def _advance_service(shipment, user):
    order = shipment.service_order
    if not order or shipment.status != S.DELIVERED:
        return
    note = f"Envío {shipment.number} entregado"
    if shipment.direction == Shipment.Direction.IN and order.status == ServiceOrder.Status.REQUESTED:
        change_status(order, ServiceOrder.Status.RECEIVED, user, note)
    elif shipment.direction == Shipment.Direction.OUT and order.status == ServiceOrder.Status.READY:
        change_status(order, ServiceOrder.Status.DELIVERED, user, note)
