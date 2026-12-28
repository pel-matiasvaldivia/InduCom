from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q
from django.utils import timezone

from apps.core.models import Line, Numbered, TotalsMixin


class Order(TotalsMixin, Numbered):
    PREFIX = "PED"

    class Status(models.TextChoices):
        PENDING = "pendiente", "Pendiente de pago"
        CONFIRMED = "confirmado", "Confirmado"
        PREPARING = "preparacion", "En preparación"
        SHIPPED = "despachado", "Despachado"
        DELIVERED = "entregado", "Entregado"
        CANCELLED = "cancelado", "Cancelado"

    class Delivery(models.TextChoices):
        SHIP = "envio", "Envío (costo a coordinar)"
        PICKUP = "retiro", "Retiro en taller"

    class PaymentMethod(models.TextChoices):
        ONLINE = "mercadopago", "Mercado Pago"
        TRANSFER = "transferencia", "Transferencia bancaria"
        AGREE = "a_convenir", "A convenir con Inducom"

    customer = models.ForeignKey(
        "customers.Customer", verbose_name="cliente", on_delete=models.PROTECT, related_name="orders"
    )
    user = models.ForeignKey("core.User", null=True, blank=True, on_delete=models.SET_NULL)
    quote = models.OneToOneField("workshop.Quote", null=True, blank=True, on_delete=models.SET_NULL)
    status = models.CharField("estado", max_length=12, choices=Status.choices, default=Status.PENDING)
    delivery = models.CharField("entrega", max_length=8, choices=Delivery.choices, default=Delivery.SHIP)
    payment_method = models.CharField(
        "forma de pago", max_length=14, choices=PaymentMethod.choices, default=PaymentMethod.TRANSFER
    )
    shipping_address = models.CharField("dirección de entrega", max_length=300, blank=True)
    contact_phone = models.CharField("teléfono de contacto", max_length=40, blank=True)
    notes = models.TextField("comentarios", blank=True, max_length=2000)

    class Meta:
        verbose_name = "pedido"
        ordering = ["-id"]

    @property
    def is_open(self):
        return self.status not in (self.Status.DELIVERED, self.Status.CANCELLED)

    @property
    def can_cancel(self):
        return self.status in (self.Status.PENDING, self.Status.CONFIRMED, self.Status.PREPARING)

    @property
    def paid(self):
        return sum((p.amount for p in self.payments.all()), 0)

    @property
    def balance(self):
        return self.total - self.paid

    @property
    def can_pay_online(self):
        return self.status != self.Status.CANCELLED and self.balance > 0


class OrderLine(Line):
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="lines")
    product = models.ForeignKey("catalog.Product", null=True, blank=True, on_delete=models.PROTECT)

    class Meta:
        ordering = ["id"]


class Payment(models.Model):
    class Method(models.TextChoices):
        TRANSFER = "transferencia", "Transferencia"
        ONLINE = "mercadopago", "Mercado Pago"
        CASH = "efectivo", "Efectivo"
        CHECK = "cheque", "Cheque / e-cheq"
        CARD = "tarjeta", "Tarjeta"
        OTHER = "otro", "Otro"

    order = models.ForeignKey(Order, null=True, blank=True, on_delete=models.PROTECT, related_name="payments")
    service_order = models.ForeignKey(
        "workshop.ServiceOrder", null=True, blank=True, on_delete=models.PROTECT, related_name="payments"
    )
    amount = models.DecimalField("importe", max_digits=14, decimal_places=2, validators=[MinValueValidator(0.01)])
    method = models.CharField("medio", max_length=14, choices=Method.choices, default=Method.TRANSFER)
    # Número de operación de Mercado Pago. Una devolución es otro renglón, negativo.
    external_id = models.CharField(max_length=40, blank=True, editable=False, db_index=True)
    reference = models.CharField("comprobante", max_length=120, blank=True)
    paid_on = models.DateField("fecha", default=timezone.localdate)
    user = models.ForeignKey("core.User", null=True, blank=True, on_delete=models.SET_NULL)

    class Meta:
        verbose_name = "pago"
        ordering = ["paid_on", "id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(order__isnull=False, service_order=None) | Q(order=None, service_order__isnull=False),
                name="payment_single_target",
            )
        ]
