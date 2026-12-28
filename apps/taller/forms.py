from decimal import Decimal

from django import forms

from apps.catalog.models import Brand, Product
from apps.core.forms import LookupWidget, MultipleFileField, StyledMixin
from apps.core.uploads import IMAGE_EXT, validate_image
from apps.customers.models import Customer
from apps.equipment.models import Equipment, MaintenancePlan
from apps.workshop.models import ServiceOrder

S = ServiceOrder.Status


def lookup(source):
    return LookupWidget(source, route="taller:lookup")


def photos(label="Fotos"):
    field = MultipleFileField(label=label, required=False, validators=[validate_image])
    field.widget.attrs["accept"] = "image/*"
    field.help_text = f"Se achican en el teléfono antes de subir. Formatos: {', '.join(sorted(e[1:] for e in IMAGE_EXT))}."
    return field


class IntakeForm(StyledMixin, forms.Form):
    """Ingreso: un equipo ya registrado, o el alta de uno nuevo en el mismo paso."""

    NEW = ("name", "equipment_kind", "brand", "model", "serial_number", "customer", "new_customer",
           "new_customer_phone", "own", "plan")
    ORDER = ("kind", "priority", "reported_issue", "accessories", "photos")

    registered = forms.ChoiceField(
        label="¿El equipo ya tiene código de Inducom?", choices=[("si", "Sí, está registrado"), ("no", "No, es nuevo")],
        initial="si", widget=forms.RadioSelect,
    )
    equipment = forms.ModelChoiceField(
        label="Equipo", required=False, widget=lookup("equipos"),
        queryset=Equipment.objects.exclude(status=Equipment.Status.RETIRED),
    )
    name = forms.CharField(label="Qué equipo es", max_length=160, required=False)
    equipment_kind = forms.ChoiceField(
        label="Tipo de equipo", choices=Product.Kind.choices, initial=Product.Kind.TOOL, required=False
    )
    brand = forms.ModelChoiceField(label="Marca", queryset=Brand.objects.all(), required=False, empty_label="Sin especificar")
    model = forms.CharField(label="Modelo", max_length=80, required=False)
    serial_number = forms.CharField(label="Número de serie", max_length=80, required=False)
    customer = forms.ModelChoiceField(
        label="Cliente", required=False, widget=lookup("clientes"), queryset=Customer.objects.filter(active=True)
    )
    new_customer = forms.CharField(
        label="Cliente que no está en la lista", max_length=160, required=False,
        help_text="La oficina recibe un aviso para completar sus datos.",
    )
    new_customer_phone = forms.CharField(label="Teléfono de ese cliente", max_length=40, required=False)
    own = forms.BooleanField(label="Es un equipo propio de Inducom", required=False)
    plan = forms.ModelChoiceField(
        label="Plan de mantenimiento", queryset=MaintenancePlan.objects.all(), required=False, empty_label="Sin plan"
    )
    kind = forms.ChoiceField(label="Trabajo a realizar", choices=ServiceOrder.Kind.choices)
    priority = forms.ChoiceField(label="Prioridad", choices=ServiceOrder.Priority.choices)
    reported_issue = forms.CharField(
        label="Falla o pedido", widget=forms.Textarea(attrs={"rows": 3}), max_length=4000
    )
    accessories = forms.CharField(label="Accesorios recibidos", max_length=250, required=False)
    photos = photos("Fotos del ingreso")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ("equipment", "name", "customer"):
            self.fields[name].conditional = True  # se exigen según lo elegido: no rotularlos «opcional»

    def _group(self, names):
        return [self[name] for name in names]

    def new_fields(self):
        return self._group(self.NEW)

    def service_fields(self):
        return self._group(self.ORDER)

    def clean(self):
        data = super().clean()
        if data.get("registered") == "si":
            if not data.get("equipment") and "equipment" not in self.errors:
                self.add_error("equipment", "Buscá el equipo o escaneá su QR.")
            return data
        data["equipment"] = None
        if not data.get("name"):
            self.add_error("name", "Indicá qué equipo es.")
        owners = [bool(data.get("customer")), bool(data.get("new_customer")), bool(data.get("own"))]
        if sum(owners) != 1 and "customer" not in self.errors:
            self.add_error("customer", "Elegí un cliente, escribí uno nuevo o marcá que es propio: uno solo.")
        serial = data.get("serial_number")
        if serial:
            same = Equipment.objects.filter(serial_number__iexact=serial)
            if data.get("brand"):
                same = same.filter(brand=data["brand"])
            if found := same.first():
                self.add_error("serial_number", f"Ya hay un equipo con esa serie: {found}. Ingresalo como registrado.")
        return data


class WorkForm(forms.Form):
    """Todo el avance de una orden en un solo envío. `antes_*` permite detectar que
    otra persona cambió el texto mientras este teléfono estaba sin conexión."""

    TEXTS = ("diagnosis", "work_done")

    diagnosis = forms.CharField(label="Diagnóstico", required=False, widget=forms.Textarea(attrs={"rows": 3}))
    work_done = forms.CharField(label="Trabajo realizado", required=False, widget=forms.Textarea(attrs={"rows": 3}))
    antes_diagnosis = forms.CharField(required=False, widget=forms.HiddenInput)
    antes_work_done = forms.CharField(required=False, widget=forms.HiddenInput)
    photos = photos()
    stage = forms.ChoiceField(
        label="Las fotos son", required=False, initial="proceso",
        choices=[("ingreso", "Del ingreso"), ("proceso", "Durante el trabajo"), ("final", "Del resultado final")],
    )
    status = forms.ChoiceField(label="Estado de la orden", required=False)
    note = forms.CharField(
        label="Comentario para el cliente", max_length=250, required=False, help_text="Se envía junto con el cambio de estado."
    )

    def __init__(self, *args, order, **kwargs):
        texts = {name: getattr(order, name) for name in self.TEXTS}
        super().__init__(*args, initial={**texts, **{f"antes_{k}": v for k, v in texts.items()}}, **kwargs)
        self.fields["status"].choices = [("", f"Sigue «{order.get_status_display()}»")] + [
            (s.value, f"Pasar a «{s.label}»") for s in next_statuses(order)
        ]


def next_statuses(order):
    """Estados que maneja el técnico. Aprobar, cancelar o presupuestar es de la oficina."""
    if order.is_closed or order.status == S.WAIT_APPROVAL:
        return []
    if order.status == S.REQUESTED:
        return [S.RECEIVED]
    return [s for s in (S.DIAGNOSIS, S.REPAIRING, S.WAIT_PARTS, S.READY, S.DELIVERED) if s != order.status]


class PartForm(forms.Form):
    product = forms.ModelChoiceField(
        label="Repuesto", widget=lookup("repuestos"),
        queryset=Product.objects.filter(active=True, serialized=False),
    )
    quantity = forms.DecimalField(
        label="Cantidad", min_value=Decimal("0.01"), max_digits=10, decimal_places=2, initial=1,
        widget=forms.NumberInput(attrs={"inputmode": "decimal"}),
    )


class PlanForm(forms.Form):
    plan = forms.ModelChoiceField(
        label="Plan de mantenimiento", queryset=MaintenancePlan.objects.all(), required=False, empty_label="Sin plan"
    )
