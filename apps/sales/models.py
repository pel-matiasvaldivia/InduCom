from django.core.files.storage import storages
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q
from django.utils import timezone

from apps.core.models import BillableMixin, Line, Numbered, TotalsMixin
from apps.core.uploads import validate_document


class Order(BillableMixin, TotalsMixin, Numbered):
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

    @property
    def document(self):
        return self.order or self.service_order


def private_storage():
    return storages["private"]


class Invoice(models.Model):
    """Comprobante fiscal emitido por fuera (ARCA) y registrado para su control."""

    class Kind(models.TextChoices):
        A = "fa", "Factura A"
        B = "fb", "Factura B"
        C = "fc", "Factura C"
        NOTE_A = "nca", "Nota de crédito A"
        NOTE_B = "ncb", "Nota de crédito B"
        NOTE_C = "ncc", "Nota de crédito C"

    order = models.ForeignKey(Order, null=True, blank=True, on_delete=models.PROTECT, related_name="invoices")
    service_order = models.ForeignKey(
        "workshop.ServiceOrder", null=True, blank=True, on_delete=models.PROTECT, related_name="invoices"
    )
    kind = models.CharField("tipo", max_length=3, choices=Kind.choices, default=Kind.A)
    number = models.CharField("número", max_length=20, help_text="Punto de venta y número. Ej.: 0001-00000123")
    issued_on = models.DateField("fecha de emisión", default=timezone.localdate)
    amount = models.DecimalField(
        "importe con IVA", max_digits=14, decimal_places=2, validators=[MinValueValidator(0.01)]
    )
    file = models.FileField(
        "PDF", upload_to="comprobantes/%Y/%m/", storage=private_storage, blank=True, validators=[validate_document]
    )
    user = models.ForeignKey("core.User", null=True, blank=True, on_delete=models.SET_NULL, editable=False)

    class Meta:
        verbose_name = "comprobante"
        ordering = ["-issued_on", "-id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(order__isnull=False, service_order=None) | Q(order=None, service_order__isnull=False),
                name="invoice_single_target",
            ),
            models.UniqueConstraint(
                fields=["kind", "number"], name="unique_invoice_number",
                violation_error_message="Ya hay un comprobante registrado con ese tipo y número.",
            ),
        ]

    def __str__(self):
        return f"{self.get_kind_display()} {self.number}"

    @property
    def is_credit(self):
        return self.kind.startswith("nc")

    @property
    def signed_amount(self):
        return -self.amount if self.is_credit else self.amount

    @property
    def document(self):
        return self.order or self.service_order
