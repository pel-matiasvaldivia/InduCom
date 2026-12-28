from decimal import Decimal

from django import forms
from django.contrib.auth.password_validation import validate_password
from django.forms import inlineformset_factory

from apps.catalog.models import Brand, Category, Product, StockMovement
from apps.core import geo
from apps.core.access import OFFICE, WORKSHOP
from apps.core.forms import LookupWidget, MultipleFileField, StyledMixin
from apps.core.models import Company, Lead, User, Vat
from apps.core.uploads import validate_document, validate_image
from apps.customers.models import Contact, Customer, Site
from apps.equipment.models import Equipment, MaintenancePlan, PlanTask
from apps.sales.models import Invoice, OrderLine, Payment
from apps.shipping.models import Carrier, Shipment
from apps.workshop.models import Attachment, Quote, QuoteLine, ServiceLine, ServiceOrder

VAT_CHOICES = [(Decimal(v), label) for v, label in Vat.choices]


class ModelForm(StyledMixin, forms.ModelForm):
    pass


class LocatedMixin:
    """Ubica el lugar al guardar. Si cambia la localidad, se vuelve a buscar cuando haga falta."""

    def clean(self):
        data = super().clean()
        text = data.get("location", "")
        if "location" in self.changed_data and text:
            self.point = geo.parse_point(text)
            if self.point is None:
                self.add_error("location", "No pudimos leer la ubicación. Pegá el enlace de Google Maps del lugar o sus coordenadas.")
        elif not text and {"location", "city", "province"} & set(self.changed_data):
            self.point = (None, None)
        return data

    def save(self, commit=True):
        if getattr(self, "point", None):
            self.instance.latitude, self.instance.longitude = self.point
        return super().save(commit)


class VatMixin:
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["vat_rate"] = forms.TypedChoiceField(
            label="IVA", choices=VAT_CHOICES, coerce=Decimal, initial=Decimal("21.00")
        )

    def clean_quantity(self):
        value = self.cleaned_data["quantity"]
        if value <= 0:
            raise forms.ValidationError("Debe ser mayor que cero.")
        return value

    def clean_unit_price(self):
        value = self.cleaned_data["unit_price"]
        if value < 0:
            raise forms.ValidationError("No puede ser negativo.")
        return value


class CustomerForm(LocatedMixin, ModelForm):
    class Meta:
        model = Customer
        fields = ["name", "cuit", "tax_condition", "email", "phone", "address", "city", "province", "postal_code",
                  "location", "road_km", "seller", "receives_notifications", "active", "notes"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["seller"].queryset = User.objects.filter(is_active=True, role__in=OFFICE)


class ContactForm(ModelForm):
    class Meta:
        model = Contact
        fields = ["name", "position", "email", "phone", "receives_notifications"]


class SiteForm(LocatedMixin, ModelForm):
    class Meta:
        model = Site
        fields = ["name", "address", "city", "province", "location", "road_km"]


class CategoryForm(ModelForm):
    class Meta:
        model = Category
        fields = ["name", "description", "icon", "position"]


class BrandForm(ModelForm):
    class Meta:
        model = Brand
        fields = ["name"]


class ProductForm(ModelForm):
    class Meta:
        model = Product
        fields = ["name", "sku", "kind", "condition", "category", "brand", "model", "summary", "description", "specs",
                  "price", "vat_rate", "cost", "serialized", "min_stock", "location", "warranty_months",
                  "maintenance_plan", "compatible_with", "published", "featured", "active"]
        widgets = {"description": forms.Textarea(attrs={"rows": 5}), "specs": forms.Textarea(attrs={"rows": 5})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["compatible_with"].queryset = Product.objects.filter(
            kind__in=[Product.Kind.MACHINE, Product.Kind.TOOL]
        ).exclude(pk=self.instance.pk)
        self.fields["compatible_with"].help_text = "Máquinas o herramientas que usan este repuesto (Ctrl para varias)."

    def clean_serialized(self):
        value = self.cleaned_data["serialized"]
        if self.instance.pk and value != self.instance.serialized:
            if self.instance.movements.exists() or self.instance.units.exists():
                raise forms.ValidationError("No se puede cambiar: el producto ya tiene movimientos o unidades.")
        return value


class ProductImagesForm(forms.Form):
    images = MultipleFileField(label="Agregar fotos", validators=[validate_image])


class StockForm(forms.Form):
    reason = forms.ChoiceField(
        label="Motivo",
        choices=[
            (r.value, r.label)
            for r in (StockMovement.Reason.PURCHASE, StockMovement.Reason.ADJUST,
                      StockMovement.Reason.RECOVERED, StockMovement.Reason.RETURN)
        ],
    )
    quantity = forms.DecimalField(
        label="Cantidad", max_digits=10, decimal_places=2, help_text="Negativa para dar salida por ajuste."
    )
    reference = forms.CharField(label="Referencia", max_length=120, required=False)

    def clean(self):
        data = super().clean()
        if (data.get("quantity") or 0) < 0 and data.get("reason") != StockMovement.Reason.ADJUST:
            self.add_error("quantity", "Sólo un ajuste puede ser negativo.")
        return data


class UnitsForm(forms.Form):
    serials = forms.CharField(
        label="Números de serie", widget=forms.Textarea(attrs={"rows": 3}),
        help_text="Uno por línea. Si la unidad no tiene número de serie, escribí un guion (-).",
    )

    def clean_serials(self):
        lines = [s.strip() for s in self.cleaned_data["serials"].splitlines() if s.strip()]
        real = [s for s in lines if s != "-"]
        if len(real) != len(set(real)):
            raise forms.ValidationError("Hay números de serie repetidos.")
        if len(lines) > 200:
            raise forms.ValidationError("Hasta 200 unidades por vez.")
        if any(len(s) > 80 for s in real):
            raise forms.ValidationError("Hay un número de serie demasiado largo.")
        return ["" if s == "-" else s for s in lines]


class PlanForm(ModelForm):
    class Meta:
        model = MaintenancePlan
        fields = ["name", "description"]


class PlanTaskForm(ModelForm):
    class Meta:
        model = PlanTask
        fields = ["name", "interval_days", "instructions"]
        widgets = {"instructions": forms.Textarea(attrs={"rows": 1})}


PlanTaskFormSet = inlineformset_factory(MaintenancePlan, PlanTask, form=PlanTaskForm, extra=0, min_num=1, validate_min=True)


class EquipmentForm(ModelForm):
    class Meta:
        model = Equipment
        fields = ["name", "customer", "site", "location", "product", "kind", "brand", "model", "serial_number",
                  "condition", "acquired_on", "warranty_until", "maintenance_plan", "parent", "notes"]
        widgets = {
            "customer": LookupWidget("clientes"), "site": LookupWidget("plantas"),
            "product": LookupWidget("serializados"), "parent": LookupWidget("equipos"),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["product"].queryset = Product.objects.filter(serialized=True)

    def clean(self):
        data = super().clean()
        site, customer = data.get("site"), data.get("customer")
        if site and site.customer != customer:
            self.add_error("site", "La planta no pertenece al cliente elegido.")
        if self.instance.pk:
            if self.instance.status == Equipment.Status.RESERVED and "customer" in self.changed_data:
                self.add_error("customer", "El equipo está reservado en un pedido.")
            ancestor = data.get("parent")
            while ancestor:
                if ancestor.pk == self.instance.pk:
                    self.add_error("parent", "Un equipo no puede formar parte de sí mismo.")
                    break
                ancestor = ancestor.parent
        return data


class NoteForm(forms.Form):
    title = forms.CharField(label="Título", max_length=200)
    detail = forms.CharField(label="Detalle", required=False, widget=forms.Textarea(attrs={"rows": 2}))
    visible = forms.BooleanField(label="Visible para el cliente", required=False)


class TechnicianMixin:
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["technician"].queryset = User.objects.filter(is_active=True, role__in=WORKSHOP)


class ServiceCreateForm(TechnicianMixin, ModelForm):
    class Meta:
        model = ServiceOrder
        fields = ["equipment", "kind", "priority", "reported_issue", "accessories", "technician", "promised_for"]
        widgets = {"equipment": LookupWidget("equipos")}


class ServiceWorkForm(TechnicianMixin, ModelForm):
    class Meta:
        model = ServiceOrder
        fields = ["diagnosis", "work_done", "technician", "priority", "promised_for", "accessories", "internal_notes"]


class ServiceLineForm(VatMixin, ModelForm):
    class Meta:
        model = ServiceLine
        fields = ["product", "kind", "description", "quantity", "unit_price", "vat_rate"]
        widgets = {"product": LookupWidget("repuestos")}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["product"].queryset = Product.objects.filter(active=True, serialized=False)
        self.fields["product"].help_text = "Al elegirlo se descuenta del stock."


class StatusForm(forms.Form):
    status = forms.ChoiceField(label="Nuevo estado")
    note = forms.CharField(label="Comentario para el cliente", max_length=250, required=False)
    notify = forms.BooleanField(label="Avisar al cliente", required=False, initial=True)

    def __init__(self, *args, current, **kwargs):
        super().__init__(*args, **kwargs)
        S = ServiceOrder.Status
        order = list(S)
        options = [s for s in order if s not in (S.REQUESTED, current)]
        self.fields["status"].choices = [(s.value, s.label) for s in options]
        later = [s for s in options if order.index(s) > order.index(current)]
        self.initial.setdefault("status", later[0] if later else options[0])


class AttachmentForm(forms.Form):
    files = MultipleFileField(label="Fotos o PDF", validators=[validate_document])
    stage = forms.ChoiceField(label="Etapa", choices=Attachment.Stage.choices, initial=Attachment.Stage.DURING)
    caption = forms.CharField(label="Descripción", max_length=160, required=False)
    visible = forms.BooleanField(label="Visible para el cliente", required=False, initial=True)


class PaymentForm(ModelForm):
    class Meta:
        model = Payment
        fields = ["amount", "method", "reference", "paid_on"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Los de Mercado Pago se registran solos; cargarlos a mano los duplicaría
        self.fields["method"].choices = [c for c in Payment.Method.choices if c[0] != Payment.Method.ONLINE]


class InvoiceForm(ModelForm):
    class Meta:
        model = Invoice
        fields = ["kind", "number", "issued_on", "amount", "file"]


class DateRangeForm(StyledMixin, forms.Form):
    desde = forms.DateField(label="Desde", required=False)
    hasta = forms.DateField(label="Hasta", required=False)


class QuoteForm(ModelForm):
    class Meta:
        model = Quote
        fields = ["customer", "service_order", "title", "valid_until", "delivery_time", "payment_terms", "notes"]
        widgets = {"customer": LookupWidget("clientes"), "service_order": LookupWidget("ordenes")}
        help_texts = {"service_order": "Sólo para reparaciones. Vacío = presupuesto de venta."}

    def clean(self):
        data = super().clean()
        order = data.get("service_order")
        if order and order.customer != data.get("customer"):
            self.add_error("service_order", "La orden pertenece a otro cliente.")
        return data


class QuoteLineForm(VatMixin, ModelForm):
    class Meta:
        model = QuoteLine
        fields = ["product", "description", "quantity", "unit_price", "vat_rate"]
        widgets = {"product": LookupWidget("productos")}


QuoteLineFormSet = inlineformset_factory(Quote, QuoteLine, form=QuoteLineForm, extra=0, min_num=1, validate_min=True)


class ChargeForm(VatMixin, ModelForm):
    class Meta:
        model = OrderLine
        fields = ["description", "quantity", "unit_price", "vat_rate"]


class ShipmentForm(ModelForm):
    class Meta:
        model = Shipment
        fields = ["direction", "customer", "order", "service_order", "carrier", "tracking_number", "address",
                  "packages", "weight_kg", "cost", "contents"]
        widgets = {
            "customer": LookupWidget("clientes"), "order": LookupWidget("pedidos"),
            "service_order": LookupWidget("ordenes"),
        }
        help_texts = {"cost": "Neto. En un envío nuevo, si queda vacío se usa el estimado por distancia."}

    def clean(self):
        data = super().clean()
        for name in ("order", "service_order"):
            if data.get(name) and data[name].customer != data.get("customer"):
                self.add_error(name, "Pertenece a otro cliente.")
        if data.get("order") and data.get("service_order"):
            self.add_error("service_order", "Asociá el envío a un pedido o a una orden, no a ambos.")
        return data


class ShipmentEventForm(forms.Form):
    status = forms.ChoiceField(
        label="Estado", choices=[c for c in Shipment.Status.choices if c[0] != Shipment.Status.PREPARING]
    )
    place = forms.CharField(label="Lugar", max_length=120, required=False)
    note = forms.CharField(label="Detalle", max_length=250, required=False)


class CarrierForm(ModelForm):
    class Meta:
        model = Carrier
        fields = ["name", "phone", "tracking_url"]


class LeadForm(ModelForm):
    class Meta:
        model = Lead
        fields = ["status", "notes"]


class CompanyForm(LocatedMixin, ModelForm):
    class Meta:
        model = Company
        exclude = []


class InviteForm(forms.Form):
    email = forms.EmailField(label="Correo")
    name = forms.CharField(label="Nombre", max_length=150, required=False)


class UserForm(ModelForm):
    password = forms.CharField(
        label="Contraseña nueva", required=False, widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
        help_text="Dejala vacía para conservar la actual.",
    )

    class Meta:
        model = User
        fields = ["email", "first_name", "last_name", "phone", "role", "customer", "is_active"]
        widgets = {"customer": LookupWidget("clientes")}
        help_texts = {
            "role": "Superadmin: todo. Administrativo contable: facturación, cobros y consulta de órdenes. "
            "Ventas: clientes, presupuestos, pedidos y taller. Técnico: sólo la aplicación del taller.",
            "customer": "Sólo para usuarios con rol Cliente.",
        }

    def clean_email(self):
        return self.cleaned_data["email"].lower()

    def clean(self):
        data = super().clean()
        is_customer = data.get("role") == User.Role.CUSTOMER
        if is_customer and not data.get("customer"):
            self.add_error("customer", "Un usuario cliente debe estar asociado a un cliente.")
        if not is_customer:
            data["customer"] = None
        admin = User.Role.ADMIN
        stays = data.get("role") == admin and data.get("is_active")
        if self.instance.pk and not stays and User.objects.filter(pk=self.instance.pk, role=admin).exists():
            if not User.objects.filter(role=admin, is_active=True).exclude(pk=self.instance.pk).exists():
                self.add_error("role", "Es el único superadmin activo: designá otro antes de cambiarlo.")
        if data.get("password"):
            try:
                validate_password(data["password"], self.instance)
            except forms.ValidationError as exc:
                self.add_error("password", exc)
        elif not self.instance.pk:
            self.add_error("password", "Definí una contraseña inicial.")
        return data

    def save(self, commit=True):
        if self.cleaned_data.get("password"):
            self.instance.set_password(self.cleaned_data["password"])
        return super().save(commit)


