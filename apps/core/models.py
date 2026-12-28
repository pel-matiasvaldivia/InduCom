import uuid
from decimal import ROUND_HALF_UP, Decimal

from django.contrib.auth.models import AbstractUser, BaseUserManager
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone

CENT = Decimal("0.01")


def cents(value):
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


class UserManager(BaseUserManager):
    use_in_migrations = True

    def create_user(self, email, password=None, **extra):
        if not email:
            raise ValueError("El correo es obligatorio")
        user = self.model(email=email.strip().lower(), **extra)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_superuser(self, email, password=None, **extra):
        extra.update(role=User.Role.ADMIN, is_staff=True, is_superuser=True)
        return self.create_user(email, password, **extra)


class User(AbstractUser):
    class Role(models.TextChoices):
        ADMIN = "admin", "Superadmin"
        ACCOUNTING = "contable", "Administrativo contable"
        SALES = "ventas", "Ventas"
        TECH = "tecnico", "Técnico"
        CUSTOMER = "cliente", "Cliente"

    username = None
    email = models.EmailField("correo", unique=True)
    role = models.CharField("rol", max_length=10, choices=Role.choices, default=Role.CUSTOMER)
    phone = models.CharField("teléfono", max_length=40, blank=True)
    customer = models.ForeignKey(
        "customers.Customer", verbose_name="cliente", null=True, blank=True,
        on_delete=models.PROTECT, related_name="users",
    )

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = []
    objects = UserManager()

    class Meta:
        verbose_name = "usuario"
        ordering = ["first_name", "email"]

    def __str__(self):
        return self.get_full_name() or self.email

    @property
    def is_team(self):
        return self.role != self.Role.CUSTOMER


class Located(models.Model):
    """Punto en el mapa, tomado de un enlace de Google Maps, de coordenadas o de la localidad."""

    location = models.CharField(
        "ubicación en el mapa", max_length=600, blank=True,
        help_text="Enlace de Google Maps (Compartir > Copiar enlace) o coordenadas.",
    )
    latitude = models.FloatField(null=True, blank=True, editable=False)
    longitude = models.FloatField(null=True, blank=True, editable=False)

    class Meta:
        abstract = True


class Destination(Located):
    road_km = models.PositiveIntegerField(
        "distancia por ruta (km)", null=True, blank=True,
        help_text="Sólo ida, desde el taller. Si queda vacía se estima.",
    )

    class Meta:
        abstract = True


class Company(Located):
    """Datos de la empresa: una única fila, editable desde el panel."""

    name = models.CharField("nombre comercial", max_length=120, default="Inducom")
    legal_name = models.CharField("razón social", max_length=160, blank=True)
    cuit = models.CharField("CUIT", max_length=20, blank=True)
    email = models.EmailField("correo", blank=True)
    phone = models.CharField("teléfono", max_length=40, blank=True)
    whatsapp = models.CharField(
        "WhatsApp", max_length=20, blank=True, help_text="Sólo números, con código de país. Ej.: 5491123456789"
    )
    address = models.CharField("dirección", max_length=200, blank=True)
    google_url = models.URLField(
        "ficha de Google", max_length=600, blank=True, help_text="Para «Cómo llegar» y «Ver reseñas» en el sitio."
    )
    google_place = models.CharField(
        "nombre y dirección en Google", max_length=250, blank=True,
        help_text="Tal como figura en la ficha. Se usa para el mapa del sitio y las rutas.",
    )
    google_rating = models.DecimalField(
        "calificación en Google", max_digits=2, decimal_places=1, null=True, blank=True,
        validators=[MinValueValidator(1), MaxValueValidator(5)],
        help_text="Copiala de tu ficha; se muestra sólo si también cargás la cantidad de reseñas.",
    )
    google_reviews = models.PositiveIntegerField("cantidad de reseñas en Google", null=True, blank=True)
    freight_base = models.DecimalField(
        "flete: cargo fijo", max_digits=12, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0)]
    )
    freight_km = models.DecimalField(
        "flete: precio por km", max_digits=12, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0)],
        help_text="Neto, sin IVA, por km de ida. Sin este valor se muestra la distancia pero no el costo.",
    )
    freight_min = models.DecimalField(
        "flete: mínimo", max_digits=12, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0)]
    )
    hours = models.CharField("horario de atención", max_length=120, blank=True)
    bank_details = models.TextField(
        "datos para transferencias", blank=True, help_text="Se muestran al cliente al finalizar una compra."
    )
    quote_terms = models.TextField(
        "condiciones de los presupuestos", blank=True,
        default="Precios expresados en pesos argentinos. Validez sujeta a la fecha indicada.",
    )
    quote_validity_days = models.PositiveSmallIntegerField("validez de presupuestos (días)", default=15)
    repair_warranty_days = models.PositiveSmallIntegerField("garantía de reparaciones (días)", default=90)
    maintenance_notice_days = models.PositiveSmallIntegerField(
        "aviso de mantenimiento (días antes)", default=15
    )

    class Meta:
        verbose_name = "empresa"

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def get(cls):
        return cls.objects.get_or_create(pk=1)[0]


class Sequence(models.Model):
    prefix = models.CharField(max_length=10, primary_key=True)
    last = models.PositiveIntegerField(default=0)


class Numbered(models.Model):
    """Documento con numeración correlativa y enlace público no adivinable."""

    PREFIX = ""
    number = models.CharField("número", max_length=20, unique=True, editable=False)
    token = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    created_at = models.DateTimeField("creado", default=timezone.now, editable=False)

    class Meta:
        abstract = True

    def __str__(self):
        return self.number

    def save(self, *args, **kwargs):
        if not self.number:
            from .services import next_number

            self.number = next_number(self.PREFIX)
        super().save(*args, **kwargs)


class Vat(models.TextChoices):
    V21 = "21.00", "21 %"
    V105 = "10.50", "10,5 %"
    V0 = "0.00", "Exento"


class Line(models.Model):
    """Renglón valorizado. Los precios unitarios son siempre netos (sin IVA)."""

    description = models.CharField("descripción", max_length=250)
    quantity = models.DecimalField("cantidad", max_digits=10, decimal_places=2, default=1)
    unit_price = models.DecimalField("precio neto", max_digits=14, decimal_places=2, default=0)
    vat_rate = models.DecimalField("IVA %", max_digits=5, decimal_places=2, default=Decimal("21.00"))

    class Meta:
        abstract = True

    def __str__(self):
        return self.description

    @property
    def net(self):
        return cents(self.quantity * self.unit_price)

    @property
    def vat(self):
        return cents(self.net * self.vat_rate / 100)

    @property
    def total(self):
        return self.net + self.vat


class TotalsMixin:
    """Requiere un related_name `lines` con objetos Line."""

    @property
    def net_total(self):
        return sum((line.net for line in self.lines.all()), Decimal(0))

    @property
    def vat_total(self):
        return sum((line.vat for line in self.lines.all()), Decimal(0))

    @property
    def total(self):
        return self.net_total + self.vat_total


class BillableMixin:
    """Requiere `total` y los related_name `payments` e `invoices`."""

    @property
    def paid(self):
        return sum((p.amount for p in self.payments.all()), Decimal(0))

    @property
    def balance(self):
        return self.total - self.paid

    @property
    def invoiced(self):
        return sum((i.signed_amount for i in self.invoices.all()), Decimal(0))

    @property
    def uninvoiced(self):
        return self.total - self.invoiced


class Notification(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="notifications")
    title = models.CharField(max_length=160)
    body = models.TextField(blank=True)
    url = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["user", "read_at"])]

    def __str__(self):
        return self.title


class OutboundEmail(models.Model):
    """Cola de correos: se escribe en la transacción y la despacha el worker."""

    class Status(models.TextChoices):
        PENDING = "pendiente", "Pendiente"
        SENT = "enviado", "Enviado"
        FAILED = "fallido", "Fallido"

    MAX_ATTEMPTS = 6

    to = models.EmailField("destinatario")
    subject = models.CharField("asunto", max_length=200)
    body = models.TextField("mensaje")
    action_label = models.CharField(max_length=60, blank=True)
    action_url = models.CharField(max_length=400, blank=True)
    status = models.CharField("estado", max_length=10, choices=Status.choices, default=Status.PENDING)
    attempts = models.PositiveSmallIntegerField("intentos", default=0)
    next_attempt_at = models.DateTimeField(default=timezone.now)
    created_at = models.DateTimeField("creado", default=timezone.now)
    sent_at = models.DateTimeField("enviado", null=True, blank=True)
    error = models.TextField("error", blank=True)

    class Meta:
        verbose_name = "correo"
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["status", "next_attempt_at"])]

    def __str__(self):
        return self.subject


class JobRun(models.Model):
    name = models.CharField(max_length=60, primary_key=True)
    last_date = models.DateField()


class Submission(models.Model):
    """Envío ya procesado de la aplicación del taller. Evita duplicar cuando la
    señal se corta después de guardar y el teléfono vuelve a mandar lo mismo."""

    key = models.UUIDField(primary_key=True)
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    url = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(default=timezone.now)


class Lead(models.Model):
    class Status(models.TextChoices):
        NEW = "nueva", "Nueva"
        CONTACTED = "contactada", "Contactada"
        CLOSED = "cerrada", "Cerrada"

    class Topic(models.TextChoices):
        BUY = "compra", "Comprar un equipo"
        REPAIR = "reparacion", "Reparar una herramienta"
        SHARPEN = "afilado", "Afilado"
        PLAN = "mantenimiento", "Plan de mantenimiento"
        PARTS = "repuestos", "Repuestos"
        OTHER = "otro", "Otra consulta"

    name = models.CharField("nombre", max_length=120)
    company = models.CharField("empresa", max_length=160, blank=True)
    email = models.EmailField("correo")
    phone = models.CharField("teléfono", max_length=40, blank=True)
    topic = models.CharField("motivo", max_length=15, choices=Topic.choices, default=Topic.OTHER)
    message = models.TextField("mensaje", max_length=4000)
    status = models.CharField("estado", max_length=12, choices=Status.choices, default=Status.NEW)
    notes = models.TextField("notas internas", blank=True)
    created_at = models.DateTimeField("recibida", default=timezone.now)

    class Meta:
        verbose_name = "consulta"
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.name} ({self.get_topic_display()})"
