import uuid
from datetime import timedelta

from django.db import models
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from apps.catalog.models import Product


class MaintenancePlan(models.Model):
    name = models.CharField("nombre", max_length=120, unique=True)
    description = models.TextField("descripción", blank=True)

    class Meta:
        verbose_name = "plan de mantenimiento"
        ordering = ["name"]

    def __str__(self):
        return self.name


class PlanTask(models.Model):
    plan = models.ForeignKey(MaintenancePlan, on_delete=models.CASCADE, related_name="tasks")
    name = models.CharField("tarea", max_length=160)
    interval_days = models.PositiveIntegerField("cada (días)")
    instructions = models.TextField("instrucciones", blank=True)

    class Meta:
        verbose_name = "tarea"
        ordering = ["interval_days", "name"]
        constraints = [models.CheckConstraint(condition=Q(interval_days__gt=0), name="task_interval_positive")]

    def __str__(self):
        return self.name


class Equipment(models.Model):
    """Unidad física con identidad propia: código, QR e historial."""

    class Status(models.TextChoices):
        AVAILABLE = "disponible", "Disponible para la venta"
        RESERVED = "reservado", "Reservado"
        OPERATIONAL = "operativo", "Operativo"
        WORKSHOP = "en_taller", "En taller"
        OUT = "fuera_servicio", "Fuera de servicio"
        RETIRED = "baja", "Dado de baja"

    code = models.CharField("código", max_length=20, unique=True, editable=False)
    uid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    product = models.ForeignKey(
        Product, verbose_name="producto del catálogo", null=True, blank=True,
        on_delete=models.PROTECT, related_name="units",
        help_text="Obligatorio para unidades propias en venta.",
    )
    name = models.CharField("denominación", max_length=160)
    kind = models.CharField("tipo", max_length=12, choices=Product.Kind.choices, default=Product.Kind.TOOL)
    brand = models.ForeignKey(
        "catalog.Brand", verbose_name="marca", null=True, blank=True, on_delete=models.PROTECT
    )
    model = models.CharField("modelo", max_length=80, blank=True)
    serial_number = models.CharField("número de serie", max_length=80, blank=True)
    condition = models.CharField(
        "condición", max_length=16, choices=Product.Condition.choices, default=Product.Condition.NEW
    )
    status = models.CharField("estado", max_length=16, choices=Status.choices, default=Status.OPERATIONAL)
    customer = models.ForeignKey(
        "customers.Customer", verbose_name="cliente", null=True, blank=True,
        on_delete=models.PROTECT, related_name="equipment", help_text="Vacío = propiedad de Inducom.",
    )
    site = models.ForeignKey(
        "customers.Site", verbose_name="planta", null=True, blank=True, on_delete=models.SET_NULL,
        related_name="equipment",
    )
    location = models.CharField("sector / ubicación", max_length=120, blank=True)
    parent = models.ForeignKey(
        "self", verbose_name="forma parte de", null=True, blank=True, on_delete=models.SET_NULL,
        related_name="components",
    )
    acquired_on = models.DateField("fecha de venta o alta", null=True, blank=True)
    warranty_until = models.DateField("garantía hasta", null=True, blank=True)
    maintenance_plan = models.ForeignKey(
        MaintenancePlan, verbose_name="plan de mantenimiento", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="equipment",
    )
    order_line = models.ForeignKey(
        "sales.OrderLine", null=True, blank=True, on_delete=models.SET_NULL, related_name="units", editable=False
    )
    notes = models.TextField("notas internas", blank=True)
    created_at = models.DateTimeField("registrado", default=timezone.now, editable=False)

    class Meta:
        verbose_name = "equipo"
        ordering = ["-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["brand", "serial_number"], condition=~Q(serial_number=""), name="unique_brand_serial",
                violation_error_message="Ya hay un equipo registrado con esa marca y número de serie.",
            )
        ]

    def __str__(self):
        return f"{self.code} · {self.name}"

    def save(self, *args, **kwargs):
        if not self.code:
            from apps.core.services import next_number

            self.code = next_number("IND")
        super().save(*args, **kwargs)

    def get_absolute_url(self):
        return reverse("equipment_public", args=[self.uid])

    @property
    def in_warranty(self):
        return bool(self.warranty_until and self.warranty_until >= timezone.localdate())

    @property
    def next_maintenance(self):
        return min(self.schedules.all(), key=lambda s: s.next_due, default=None)

    @property
    def maintenance_state(self):
        item = self.next_maintenance
        return item.state if item else ""


class MaintenanceSchedule(models.Model):
    """Próximo vencimiento de cada tarea del plan para un equipo concreto."""

    equipment = models.ForeignKey(Equipment, on_delete=models.CASCADE, related_name="schedules")
    task = models.ForeignKey(PlanTask, on_delete=models.CASCADE, related_name="schedules")
    start = models.DateField()
    last_done = models.DateField(null=True, blank=True)
    next_due = models.DateField(db_index=True)
    upcoming_notified_for = models.DateField(null=True, blank=True)
    overdue_notified_for = models.DateField(null=True, blank=True)

    class Meta:
        ordering = ["next_due", "id"]
        constraints = [models.UniqueConstraint(fields=["equipment", "task"], name="unique_equipment_task")]

    def compute_due(self):
        self.next_due = (self.last_done or self.start) + timedelta(days=self.task.interval_days)

    @property
    def days_left(self):
        return (self.next_due - timezone.localdate()).days

    @property
    def state(self):
        if self.days_left < 0:
            return "vencido"
        from apps.core.models import Company

        return "proximo" if self.days_left <= Company.get().maintenance_notice_days else "al_dia"

    @property
    def state_label(self):
        return {"vencido": "Vencido", "proximo": "Próximo", "al_dia": "Al día"}[self.state]


class EquipmentEvent(models.Model):
    class Kind(models.TextChoices):
        CREATED = "alta", "Alta"
        SALE = "venta", "Venta"
        SERVICE = "servicio", "Servicio"
        MAINTENANCE = "mantenimiento", "Mantenimiento"
        SHIPMENT = "envio", "Envío"
        NOTE = "nota", "Nota"

    equipment = models.ForeignKey(Equipment, on_delete=models.CASCADE, related_name="events")
    kind = models.CharField(max_length=15, choices=Kind.choices)
    title = models.CharField("título", max_length=200)
    detail = models.TextField("detalle", blank=True)
    visible = models.BooleanField("visible para el cliente", default=True)
    order = models.ForeignKey("workshop.ServiceOrder", null=True, blank=True, on_delete=models.SET_NULL)
    user = models.ForeignKey("core.User", null=True, blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-created_at", "-id"]
