from apps.catalog.models import Brand, Category, Product, StockMovement
from apps.core.access import ADMIN, BILLING, OFFICE
from apps.core.models import Lead, OutboundEmail, User
from apps.customers.models import Customer
from apps.equipment.models import Equipment, EquipmentEvent, MaintenancePlan
from apps.equipment.services import add_event, sync_schedules
from apps.sales.models import Order, Payment
from apps.shipping.models import Carrier, Shipment
from apps.workshop.models import Quote, ServiceOrder
from apps.workshop.services import refresh_equipment_status

from . import forms
from .crud import Section


def _low_stock(request, qs):
    if request.GET.get("bajo") == "1":
        low = Product.objects.low_stock().values_list("pk", flat=True)
        qs = qs.filter(pk__in=list(low))
    return qs


def _service_filter(request, qs):
    if request.GET.get("mias") == "1":
        qs = qs.filter(technician=request.user)
    if request.GET.get("abiertas") == "1":
        qs = qs.exclude(status__in=ServiceOrder.CLOSED)
    return qs


def _own_customers(request, qs):
    return qs.filter(seller=request.user) if request.GET.get("mios") == "1" else qs


def _maintenance_badge(equipment):
    item = equipment.next_maintenance
    return (item.state, f"{item.state_label} · {item.next_due:%d/%m/%Y}") if item else ("", "Sin plan")


def save_equipment(request, equipment, created):
    if created:
        add_event(equipment, EquipmentEvent.Kind.CREATED, "Equipo registrado", user=request.user)
    refresh_equipment_status(equipment)
    sync_schedules(equipment)


SECTIONS = [
    Section(
        "customer", "clientes", Customer, "Clientes", form=forms.CustomerForm, detail=True,
        columns=[("Cliente", "name", "text"), ("CUIT", "cuit", "text"), ("Localidad", "city", "text"),
                 ("Teléfono", "phone", "text"), ("Vendedor", "seller", "text")],
        search=("name", "cuit", "email", "city", "contacts__name"), related=("seller",),
        base=lambda: Customer.objects.distinct(), extra_filter=_own_customers, toggles=(("mios", "Mi cartera"),),
        new_label="Nuevo cliente",
    ),
    Section(
        "product", "productos", Product, "Productos y stock", form=forms.ProductForm, detail=True,
        columns=[("Producto", "name", "text"), ("SKU", "sku", "text"), ("Tipo", "get_kind_display", "call"),
                 ("Condición", "get_condition_display", "call"), ("Disponible", "available", "qty"),
                 ("Precio neto", "price", "money"),
                 ("Tienda", lambda p: ("operativo", "Publicado") if p.published else ("", "Oculto"), "badge")],
        search=("name", "sku", "model", "brand__name"), filters=("kind", "condition"), related=("brand", "category"),
        base=lambda: Product.objects.with_available(), extra_filter=_low_stock, toggles=(("bajo", "Stock bajo"),),
        new_label="Nuevo producto",
    ),
    Section(
        "equipment", "equipos", Equipment, "Equipos", form=forms.EquipmentForm, detail=True,
        columns=[("Código", "code", "text"), ("Equipo", "name", "text"), ("N.º de serie", "serial_number", "text"),
                 ("Propietario", lambda e: e.customer or "Inducom", "text"), ("Estado", "status", "badge"),
                 ("Mantenimiento", _maintenance_badge, "badge")],
        search=("code", "name", "serial_number", "model", "customer__name"), filters=("status", "kind"),
        related=("customer",), base=lambda: Equipment.objects.prefetch_related("schedules__task"),
        after_save=save_equipment, new_label="Registrar equipo",
    ),
    Section(
        "service", "ordenes", ServiceOrder, "Órdenes de servicio", detail=True, custom=True, new_label="Nueva orden", roles=BILLING,
        columns=[("Orden", "number", "text"), ("Equipo", "equipment", "text"), ("Cliente", lambda o: o.customer or "Inducom", "text"),
                 ("Tipo", "get_kind_display", "call"), ("Técnico", "technician", "text"),
                 ("Prioridad", "priority", "badge"), ("Estado", "status", "badge")],
        search=("number", "equipment__code", "equipment__name", "equipment__serial_number", "customer__name"),
        filters=("status", "kind", "priority"), related=("equipment", "customer", "technician"),
        extra_filter=_service_filter, toggles=(("abiertas", "Abiertas"), ("mias", "Asignadas a mí")),
    ),
    Section(
        "quote", "presupuestos", Quote, "Presupuestos", detail=True, custom=True, new_label="Nuevo presupuesto",
        columns=[("Número", "number", "text"), ("Asunto", "title", "text"), ("Cliente", "customer", "text"),
                 ("Válido hasta", "valid_until", "date"), ("Total", "total", "money"), ("Estado", "status", "badge")],
        search=("number", "title", "customer__name"), filters=("status",), related=("customer",),
        base=lambda: Quote.objects.prefetch_related("lines"),
    ),
    Section(
        "order", "pedidos", Order, "Pedidos", detail=True, roles=BILLING,
        columns=[("Pedido", "number", "text"), ("Cliente", "customer", "text"), ("Fecha", "created_at", "date"),
                 ("Total", "total", "money"), ("Saldo", "balance", "money"), ("Estado", "status", "badge")],
        search=("number", "customer__name", "lines__description"), filters=("status", "delivery"),
        related=("customer",), base=lambda: Order.objects.prefetch_related("lines", "payments").distinct(),
    ),
    Section(
        "payment", "cobros", Payment, "Cobros", roles=BILLING,
        columns=[("Fecha", "paid_on", "date"), ("Documento", "document", "text"),
                 ("Cliente", lambda p: p.document.customer, "text"), ("Medio", "get_method_display", "call"),
                 ("Comprobante", "reference", "text"), ("Importe", "amount", "money")],
        search=("reference", "order__number", "service_order__number", "order__customer__name",
                "service_order__customer__name"),
        filters=("method",), related=("order__customer", "service_order__customer"),
        base=lambda: Payment.objects.order_by("-paid_on", "-id"),
        hint="Los pagos se registran desde cada pedido u orden. Los de Mercado Pago entran solos.",
    ),
    Section(
        "shipment", "envios", Shipment, "Envíos", detail=True, custom=True, new_label="Nuevo envío",
        columns=[("Envío", "number", "text"), ("Sentido", "get_direction_display", "call"), ("Cliente", "customer", "text"),
                 ("Transporte", "carrier", "text"), ("Guía", "tracking_number", "text"), ("Estado", "status", "badge")],
        search=("number", "tracking_number", "customer__name", "order__number", "service_order__number"),
        filters=("status", "direction"), related=("customer", "carrier"),
    ),
    Section(
        "lead", "consultas", Lead, "Consultas de la web", form=forms.LeadForm, can_create=False, detail=True,
        columns=[("Nombre", "name", "text"), ("Empresa", "company", "text"), ("Motivo", "get_topic_display", "call"),
                 ("Recibida", "created_at", "date"), ("Estado", "status", "badge")],
        search=("name", "company", "email", "message"), filters=("status", "topic"),
    ),
    Section(
        "plan", "planes", MaintenancePlan, "Planes de mantenimiento", custom=True,
        columns=[("Plan", "name", "text"), ("Descripción", "description", "text"),
                 ("Tareas", lambda p: p.tasks.count(), "qty"), ("Equipos", lambda p: p.equipment.count(), "qty")],
        search=("name",), new_label="Nuevo plan",
    ),
    Section(
        "movement", "movimientos", StockMovement, "Movimientos de stock",
        columns=[("Fecha", "created_at", "datetime"), ("Producto", "product", "text"), ("Motivo", "get_reason_display", "call"),
                 ("Cantidad", "quantity", "qty"), ("Saldo", "balance", "qty"), ("Referencia", "reference", "text"),
                 ("Usuario", "user", "text")],
        search=("product__name", "product__sku", "reference"), filters=("reason",), related=("product", "user"),
    ),
    Section(
        "category", "categorias", Category, "Categorías", form=forms.CategoryForm, deletable=True,
        columns=[("Categoría", "name", "text"), ("Descripción", "description", "text"), ("Orden", "position", "qty")],
        search=("name",), new_label="Nueva categoría",
    ),
    Section(
        "brand", "marcas", Brand, "Marcas", form=forms.BrandForm, deletable=True,
        columns=[("Marca", "name", "text")], search=("name",), new_label="Nueva marca",
    ),
    Section(
        "carrier", "transportes", Carrier, "Transportes", form=forms.CarrierForm, deletable=True,
        columns=[("Transporte", "name", "text"), ("Teléfono", "phone", "text")], search=("name",),
        new_label="Nuevo transporte",
    ),
    Section(
        "user", "usuarios", User, "Usuarios", form=forms.UserForm, roles=(ADMIN,), write_roles=(ADMIN,),
        columns=[("Nombre", lambda u: str(u), "text"), ("Correo", "email", "text"), ("Rol", "get_role_display", "call"),
                 ("Cliente", "customer", "text"),
                 ("Acceso", lambda u: ("operativo", "Activo") if u.is_active else ("baja", "Bloqueado"), "badge")],
        search=("email", "first_name", "last_name", "customer__name"), filters=("role",), related=("customer",),
        new_label="Nuevo usuario",
    ),
    Section(
        "email", "correos", OutboundEmail, "Correos enviados", roles=(ADMIN,), write_roles=(ADMIN,),
        columns=[("Creado", "created_at", "datetime"), ("Destinatario", "to", "text"), ("Asunto", "subject", "text"),
                 ("Estado", "status", "badge"), ("Error", "error", "text")],
        search=("to", "subject"), filters=("status",),
        hint="El worker los despacha cada 20 segundos y reintenta los que fallan.",
    ),
]

NAV = [
    ("Administración", [("billing", "Facturación", BILLING), ("payment", "Cobros", BILLING)]),
    ("Taller", [("service", "Órdenes de servicio", BILLING), ("equipment", "Equipos", OFFICE),
                ("maintenance", "Mantenimientos", OFFICE), ("plan", "Planes", OFFICE)]),
    ("Ventas", [("quote", "Presupuestos", OFFICE), ("order", "Pedidos", BILLING), ("customer", "Clientes", OFFICE),
                ("lead", "Consultas", OFFICE)]),
    ("Depósito", [("product", "Productos y stock", OFFICE), ("movement", "Movimientos", OFFICE),
                  ("shipment", "Envíos", OFFICE), ("carrier", "Transportes", OFFICE)]),
    ("Configuración", [("category", "Categorías", OFFICE), ("brand", "Marcas", OFFICE), ("user", "Usuarios", (ADMIN,)),
                       ("email", "Correos", (ADMIN,)), ("company", "Empresa", (ADMIN,))]),
]
