from decimal import Decimal

from django.db import models
from django.db.models import Case, Count, DecimalField, F, Q, When
from django.db.models.functions import Cast
from django.urls import reverse
from django.utils import timezone
from django.utils.text import slugify

from apps.core.models import Vat, cents
from apps.core.uploads import validate_image


def unique_slug(instance, text):
    base = slugify(text)[:180] or "item"
    slug, n = base, 2
    while type(instance).objects.filter(slug=slug).exclude(pk=instance.pk).exists():
        slug, n = f"{base}-{n}", n + 1
    return slug


class Category(models.Model):
    class Icon(models.TextChoices):
        SAW = "sierra", "Sierra"
        KNIFE = "cuchillo", "Cuchillo circular"
        STUN = "insensibilizado", "Insensibilizado"
        HOIST = "elevacion", "Elevación"
        SHEAR = "pinza", "Pinza / tijera"
        PART = "repuesto", "Repuesto"

    name = models.CharField("nombre", max_length=80, unique=True)
    slug = models.SlugField(max_length=200, unique=True, editable=False)
    description = models.CharField("descripción", max_length=200, blank=True)
    icon = models.CharField("ilustración", max_length=20, choices=Icon.choices, default=Icon.PART)
    position = models.PositiveSmallIntegerField("orden", default=0)

    class Meta:
        verbose_name = "categoría"
        ordering = ["position", "name"]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        self.slug = self.slug or unique_slug(self, self.name)
        super().save(*args, **kwargs)


class Brand(models.Model):
    name = models.CharField("nombre", max_length=80, unique=True)

    class Meta:
        verbose_name = "marca"
        ordering = ["name"]

    def __str__(self):
        return self.name


class ProductQuerySet(models.QuerySet):
    def with_available(self):
        """`available`: unidades en venta si es serializado; si no, existencias."""
        number = DecimalField(max_digits=12, decimal_places=2)
        return self.annotate(
            units_available=Count(
                "units", filter=Q(units__status="disponible", units__customer=None), distinct=True
            )
        ).annotate(
            available=Case(
                When(serialized=True, then=Cast("units_available", number)), default=F("stock"), output_field=number
            )
        )

    def published(self):
        return self.filter(published=True, active=True)

    def low_stock(self):
        return self.with_available().filter(active=True, min_stock__gt=0, available__lte=F("min_stock"))


class Product(models.Model):
    class Kind(models.TextChoices):
        MACHINE = "maquina", "Máquina"
        TOOL = "herramienta", "Herramienta"
        SPARE = "repuesto", "Repuesto"
        PART = "parte", "Parte / conjunto"

    class Condition(models.TextChoices):
        NEW = "nuevo", "Nuevo"
        REFURBISHED = "reacondicionado", "Reacondicionado"

    sku = models.CharField("código (SKU)", max_length=40, unique=True)
    name = models.CharField("nombre", max_length=160)
    slug = models.SlugField(max_length=200, unique=True, editable=False)
    kind = models.CharField("tipo", max_length=12, choices=Kind.choices, default=Kind.TOOL)
    condition = models.CharField("condición", max_length=16, choices=Condition.choices, default=Condition.NEW)
    category = models.ForeignKey(
        Category, verbose_name="categoría", on_delete=models.PROTECT, related_name="products"
    )
    brand = models.ForeignKey(
        Brand, verbose_name="marca", null=True, blank=True, on_delete=models.PROTECT, related_name="products"
    )
    model = models.CharField("modelo", max_length=80, blank=True)
    summary = models.CharField("resumen", max_length=220, blank=True)
    description = models.TextField("descripción", blank=True)
    specs = models.TextField("ficha técnica", blank=True, help_text="Un dato por línea, con el formato Nombre: valor")
    price = models.DecimalField(
        "precio neto (sin IVA)", max_digits=14, decimal_places=2, null=True, blank=True,
        help_text="Vacío = «Consultar precio». La tienda muestra el precio final con IVA.",
    )
    cost = models.DecimalField("costo", max_digits=14, decimal_places=2, null=True, blank=True)
    vat_rate = models.DecimalField(
        "IVA", max_digits=5, decimal_places=2, choices=[(Decimal(v), label) for v, label in Vat.choices],
        default=Decimal("21.00"),
    )
    serialized = models.BooleanField(
        "se controla por unidad", default=False,
        help_text="Cada unidad se registra como equipo, con código y QR propios. La disponibilidad sale de esas unidades.",
    )
    stock = models.DecimalField("existencias", max_digits=12, decimal_places=2, default=0, editable=False)
    min_stock = models.DecimalField("stock mínimo", max_digits=12, decimal_places=2, default=0)
    location = models.CharField("ubicación en depósito", max_length=60, blank=True)
    warranty_months = models.PositiveSmallIntegerField("garantía (meses)", default=6)
    maintenance_plan = models.ForeignKey(
        "equipment.MaintenancePlan", verbose_name="plan de mantenimiento", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="products",
        help_text="Se asigna automáticamente a cada unidad vendida.",
    )
    compatible_with = models.ManyToManyField(
        "self", verbose_name="compatible con", blank=True, symmetrical=False, related_name="spares",
    )
    published = models.BooleanField("publicado en la tienda", default=False)
    featured = models.BooleanField("destacado en la portada", default=False)
    active = models.BooleanField("activo", default=True)
    created_at = models.DateTimeField(default=timezone.now, editable=False)

    objects = ProductQuerySet.as_manager()

    class Meta:
        verbose_name = "producto"
        ordering = ["name"]
        constraints = [models.CheckConstraint(condition=Q(stock__gte=0), name="product_stock_not_negative")]

    def __str__(self):
        return f"{self.name} [{self.sku}]"

    def save(self, *args, **kwargs):
        self.slug = self.slug or unique_slug(self, f"{self.name} {self.sku}")
        super().save(*args, **kwargs)

    def get_absolute_url(self):
        return reverse("shop_product", args=[self.slug])

    @property
    def final_price(self):
        if self.price is None:
            return None
        return self.price + cents(self.price * self.vat_rate / 100)

    @property
    def spec_rows(self):
        rows = []
        for line in self.specs.splitlines():
            key, sep, value = line.partition(":")
            if line.strip():
                rows.append((key.strip(), value.strip()) if sep else ("", line.strip()))
        return rows

    @property
    def cover(self):
        images = list(self.images.all())
        return images[0].image if images else None

    def current_available(self):
        if self.serialized:
            return Decimal(self.units.filter(status="disponible", customer=None).count())
        return self.stock


class ProductImage(models.Model):
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="images")
    image = models.ImageField("imagen", upload_to="productos/", validators=[validate_image])
    position = models.PositiveSmallIntegerField("orden", default=0)

    class Meta:
        ordering = ["position", "id"]


class StockMovement(models.Model):
    """Libro de existencias. Nunca se edita: cada corrección es otro movimiento."""

    class Reason(models.TextChoices):
        PURCHASE = "compra", "Ingreso por compra"
        ADJUST = "ajuste", "Ajuste de inventario"
        SALE = "venta", "Venta"
        SERVICE = "servicio", "Uso en orden de servicio"
        RETURN = "devolucion", "Devolución"
        RECOVERED = "recupero", "Recuperado de desarme"

    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="movements")
    quantity = models.DecimalField("cantidad", max_digits=12, decimal_places=2)
    balance = models.DecimalField("saldo", max_digits=12, decimal_places=2)
    reason = models.CharField("motivo", max_length=12, choices=Reason.choices)
    reference = models.CharField("referencia", max_length=120, blank=True)
    user = models.ForeignKey("core.User", null=True, blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField("fecha", default=timezone.now)

    class Meta:
        verbose_name = "movimiento de stock"
        ordering = ["-created_at", "-id"]
