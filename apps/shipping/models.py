from django.db import models
from django.urls import reverse
from django.utils import timezone

from apps.core.models import Numbered


class Carrier(models.Model):
    name = models.CharField("nombre", max_length=100, unique=True)
    phone = models.CharField("teléfono", max_length=40, blank=True)
    tracking_url = models.CharField(
        "enlace de seguimiento", max_length=300, blank=True,
        help_text="Usá {codigo} donde va el número de guía. Ej.: https://transporte.com/seguir?guia={codigo}",
    )

    class Meta:
        verbose_name = "transporte"
        ordering = ["name"]

    def __str__(self):
        return self.name


class Shipment(Numbered):
    PREFIX = "ENV"

    class Direction(models.TextChoices):
        OUT = "salida", "Salida (Inducom → cliente)"
        IN = "ingreso", "Ingreso (cliente → Inducom)"

    class Status(models.TextChoices):
        PREPARING = "preparacion", "En preparación"
        DISPATCHED = "despachado", "Despachado"
        TRANSIT = "en_transito", "En tránsito"
        DELIVERED = "entregado", "Entregado"
        ISSUE = "incidencia", "Con incidencia"

    direction = models.CharField("sentido", max_length=8, choices=Direction.choices, default=Direction.OUT)
    status = models.CharField(
        "estado", max_length=12, choices=Status.choices, default=Status.PREPARING, editable=False
    )
    customer = models.ForeignKey(
        "customers.Customer", verbose_name="cliente", on_delete=models.PROTECT, related_name="shipments"
    )
    order = models.ForeignKey(
        "sales.Order", verbose_name="pedido", null=True, blank=True, on_delete=models.PROTECT,
        related_name="shipments",
    )
    service_order = models.ForeignKey(
        "workshop.ServiceOrder", verbose_name="orden de servicio", null=True, blank=True,
        on_delete=models.PROTECT, related_name="shipments",
    )
    carrier = models.ForeignKey(
        Carrier, verbose_name="transporte", null=True, blank=True, on_delete=models.PROTECT
    )
    tracking_number = models.CharField("número de guía", max_length=80, blank=True)
    address = models.CharField("dirección", max_length=300, blank=True)
    packages = models.PositiveSmallIntegerField("bultos", default=1)
    weight_kg = models.DecimalField("peso (kg)", max_digits=8, decimal_places=2, null=True, blank=True)
    cost = models.DecimalField("costo", max_digits=14, decimal_places=2, null=True, blank=True)
    contents = models.TextField("contenido", blank=True)

    class Meta:
        verbose_name = "envío"
        ordering = ["-id"]

    def get_absolute_url(self):
        return reverse("shipment_public", args=[self.token])

    @property
    def carrier_link(self):
        if self.carrier and self.tracking_number and self.carrier.tracking_url.startswith(("https://", "http://")):
            return self.carrier.tracking_url.replace("{codigo}", self.tracking_number)
        return ""

    @property
    def equipment(self):
        """Unidades que viajan en este envío, según el pedido o la orden asociada."""
        from apps.equipment.models import Equipment

        if self.service_order_id:
            return Equipment.objects.filter(pk=self.service_order.equipment_id)
        if self.order_id:
            return Equipment.objects.filter(order_line__order_id=self.order_id)
        return Equipment.objects.none()


class ShipmentEvent(models.Model):
    shipment = models.ForeignKey(Shipment, on_delete=models.CASCADE, related_name="events")
    status = models.CharField("estado", max_length=12, choices=Shipment.Status.choices)
    place = models.CharField("lugar", max_length=120, blank=True)
    note = models.CharField("detalle", max_length=250, blank=True)
    user = models.ForeignKey("core.User", null=True, blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField("fecha", default=timezone.now)

    class Meta:
        ordering = ["-created_at", "-id"]
