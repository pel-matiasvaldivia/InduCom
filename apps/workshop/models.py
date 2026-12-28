import uuid

from django.core.files.storage import storages
from django.db import models
from django.urls import reverse
from django.utils import timezone

from apps.core.models import Line, Numbered, TotalsMixin
from apps.core.uploads import validate_document


def private_storage():
    return storages["private"]


class ServiceOrder(TotalsMixin, Numbered):
    PREFIX = "OS"

    class Kind(models.TextChoices):
        REPAIR = "reparacion", "Reparación"
        PREVENTIVE = "preventivo", "Mantenimiento preventivo"
        WARRANTY = "garantia", "Garantía"
        REFURBISH = "reacondicionado", "Reacondicionamiento"
        INSTALL = "instalacion", "Instalación / puesta en marcha"

    class Priority(models.TextChoices):
        NORMAL = "normal", "Normal"
        HIGH = "alta", "Alta"
        URGENT = "urgente", "Urgente (línea parada)"

    class Status(models.TextChoices):
        REQUESTED = "solicitada", "Solicitada"
        RECEIVED = "ingresada", "Ingresada"
        DIAGNOSIS = "diagnostico", "En diagnóstico"
        WAIT_APPROVAL = "espera_aprobacion", "Espera aprobación"
        APPROVED = "aprobada", "Aprobada"
        REPAIRING = "en_reparacion", "En reparación"
        WAIT_PARTS = "espera_repuestos", "Espera repuestos"
        READY = "lista", "Lista para entregar"
        DELIVERED = "entregada", "Entregada"
        CANCELLED = "cancelada", "Cancelada"

    CLOSED = (Status.DELIVERED, Status.CANCELLED)

    kind = models.CharField("tipo", max_length=16, choices=Kind.choices, default=Kind.REPAIR)
    priority = models.CharField("prioridad", max_length=8, choices=Priority.choices, default=Priority.NORMAL)
    status = models.CharField(
        "estado", max_length=20, choices=Status.choices, default=Status.RECEIVED, editable=False
    )
    equipment = models.ForeignKey(
        "equipment.Equipment", verbose_name="equipo", on_delete=models.PROTECT, related_name="service_orders"
    )
    customer = models.ForeignKey(
        "customers.Customer", verbose_name="cliente", null=True, blank=True, on_delete=models.PROTECT,
        related_name="service_orders", editable=False,
    )
    technician = models.ForeignKey(
        "core.User", verbose_name="técnico", null=True, blank=True, on_delete=models.SET_NULL,
        related_name="service_orders",
    )
    reported_issue = models.TextField("falla o pedido informado")
    accessories = models.CharField("accesorios recibidos", max_length=250, blank=True)
    diagnosis = models.TextField("diagnóstico", blank=True)
    work_done = models.TextField("trabajo realizado", blank=True)
    promised_for = models.DateField("entrega prevista", null=True, blank=True)
    internal_notes = models.TextField("notas internas", blank=True)
    warranty_until = models.DateField("garantía del trabajo hasta", null=True, blank=True, editable=False)
    closed_at = models.DateTimeField("cerrada", null=True, blank=True, editable=False)

    class Meta:
        verbose_name = "orden de servicio"
        ordering = ["-id"]

    @property
    def is_closed(self):
        return self.status in self.CLOSED

    @property
    def is_late(self):
        return bool(self.promised_for and not self.is_closed and self.promised_for < timezone.localdate())

    @property
    def paid(self):
        return sum((p.amount for p in self.payments.all()), 0)

    @property
    def balance(self):
        return self.total - self.paid

    @property
    def can_pay_online(self):
        return self.status in (self.Status.READY, self.Status.DELIVERED) and self.balance > 0


class ServiceLine(Line):
    class Kind(models.TextChoices):
        PART = "repuesto", "Repuesto"
        LABOR = "mano_obra", "Mano de obra"
        OTHER = "otro", "Otro"

    order = models.ForeignKey(ServiceOrder, on_delete=models.CASCADE, related_name="lines")
    kind = models.CharField("tipo", max_length=10, choices=Kind.choices, default=Kind.LABOR)
    product = models.ForeignKey(
        "catalog.Product", verbose_name="repuesto", null=True, blank=True, on_delete=models.PROTECT
    )

    class Meta:
        ordering = ["id"]


class ServiceTask(models.Model):
    """Tarea de mantenimiento a verificar dentro de una orden."""

    order = models.ForeignKey(ServiceOrder, on_delete=models.CASCADE, related_name="tasks")
    schedule = models.ForeignKey(
        "equipment.MaintenanceSchedule", null=True, blank=True, on_delete=models.SET_NULL
    )
    name = models.CharField("tarea", max_length=160)
    instructions = models.TextField(blank=True)
    done = models.BooleanField("realizada", default=False)

    class Meta:
        ordering = ["id"]


class StatusLog(models.Model):
    order = models.ForeignKey(ServiceOrder, on_delete=models.CASCADE, related_name="log")
    status = models.CharField(max_length=20, choices=ServiceOrder.Status.choices)
    note = models.CharField(max_length=250, blank=True)
    user = models.ForeignKey("core.User", null=True, blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["created_at", "id"]


class Attachment(models.Model):
    """Soporte del trabajo: fotos, informes o certificados."""

    class Stage(models.TextChoices):
        BEFORE = "ingreso", "Ingreso"
        DURING = "proceso", "Durante el trabajo"
        AFTER = "final", "Resultado final"
        DOC = "documento", "Documento"

    uid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    order = models.ForeignKey(ServiceOrder, on_delete=models.CASCADE, related_name="attachments")
    file = models.FileField(
        "archivo", upload_to="servicio/%Y/%m/", storage=private_storage, validators=[validate_document]
    )
    stage = models.CharField("etapa", max_length=10, choices=Stage.choices, default=Stage.DURING)
    caption = models.CharField("descripción", max_length=160, blank=True)
    visible = models.BooleanField("visible para el cliente", default=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["created_at", "id"]

    @property
    def is_image(self):
        return not self.file.name.lower().endswith(".pdf")

    def get_absolute_url(self):
        return reverse("attachment", args=[self.uid])


class Quote(TotalsMixin, Numbered):
    PREFIX = "P"

    class Status(models.TextChoices):
        DRAFT = "borrador", "Borrador"
        SENT = "enviado", "Enviado"
        APPROVED = "aprobado", "Aprobado"
        REJECTED = "rechazado", "Rechazado"
        EXPIRED = "vencido", "Vencido"

    customer = models.ForeignKey(
        "customers.Customer", verbose_name="cliente", on_delete=models.PROTECT, related_name="quotes"
    )
    service_order = models.ForeignKey(
        ServiceOrder, verbose_name="orden de servicio", null=True, blank=True, on_delete=models.PROTECT,
        related_name="quotes",
    )
    status = models.CharField("estado", max_length=10, choices=Status.choices, default=Status.DRAFT, editable=False)
    title = models.CharField("asunto", max_length=160)
    valid_until = models.DateField("válido hasta")
    delivery_time = models.CharField("plazo de entrega", max_length=120, blank=True)
    payment_terms = models.CharField("forma de pago", max_length=160, blank=True)
    notes = models.TextField("observaciones para el cliente", blank=True)
    author = models.ForeignKey("core.User", null=True, blank=True, on_delete=models.SET_NULL, editable=False)
    sent_at = models.DateTimeField(null=True, blank=True, editable=False)
    answered_at = models.DateTimeField(null=True, blank=True, editable=False)
    answered_by = models.CharField(max_length=160, blank=True, editable=False)
    answer_note = models.TextField(blank=True, editable=False)
    imported = models.BooleanField(default=False, editable=False)

    class Meta:
        verbose_name = "presupuesto"
        ordering = ["-id"]

    def get_absolute_url(self):
        return reverse("quote_public", args=[self.token])

    @property
    def expired(self):
        return self.valid_until < timezone.localdate()

    @property
    def can_answer(self):
        return self.status == self.Status.SENT and not self.expired


class QuoteLine(Line):
    quote = models.ForeignKey(Quote, on_delete=models.CASCADE, related_name="lines")
    product = models.ForeignKey(
        "catalog.Product", verbose_name="producto", null=True, blank=True, on_delete=models.PROTECT
    )

    class Meta:
        ordering = ["id"]
