from datetime import timedelta

from django.contrib import messages
from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST
from PIL import Image

from apps.catalog.models import Product, ProductImage
from apps.catalog.services import move_stock
from apps.core.access import ADMIN, OFFICE, TEAM, run, team
from apps.core.models import Company, Lead, User
from apps.core.pdf import pdf_response
from apps.core.services import BusinessError
from apps.customers.models import Contact, Customer, Site
from apps.customers.services import invite_to_portal
from apps.equipment.models import Equipment, EquipmentEvent, MaintenancePlan
from apps.equipment.qr import qr_data_uri
from apps.equipment.services import active_schedules, add_event, sync_plan
from apps.sales import services as sales
from apps.sales.models import Order
from apps.shipping import services as shipping
from apps.shipping.models import Shipment
from apps.workshop import services as workshop
from apps.workshop.models import Attachment, Quote, ServiceLine, ServiceOrder

from . import forms


def _errors(request, form):
    for name, errors in form.errors.items():
        label = form.fields[name].label if name in form.fields else ""
        messages.error(request, f"{label}: {' '.join(errors)}".lstrip(": "))


# --- Inicio ----------------------------------------------------------------


@team()
def dashboard(request):
    office = request.user.role in OFFICE
    counts = dict(
        ServiceOrder.objects.exclude(status__in=ServiceOrder.CLOSED).values_list("status").annotate(n=Count("id"))
        .order_by()
    )
    orders = (
        ServiceOrder.objects.exclude(status__in=ServiceOrder.CLOSED)
        .select_related("equipment", "customer", "technician")
    )
    if request.user.role == User.Role.TECH:
        orders = orders.filter(Q(technician=request.user) | Q(technician=None))
    limit = timezone.localdate() + timedelta(days=Company.get().maintenance_notice_days)
    rank = {"urgente": 0, "alta": 1, "normal": 2}
    context = {
        "board": [(s.value, s.label, counts.get(s.value, 0)) for s in ServiceOrder.Status if s not in ServiceOrder.CLOSED],
        "orders": sorted(orders[:200], key=lambda o: (rank[o.priority], not o.is_late, o.id))[:12],
        "due": active_schedules().filter(next_due__lte=limit)[:10],
        "low": Product.objects.low_stock()[:8],
        "office": office,
    }
    if office:
        context.update(
            sales=Order.objects.filter(status__in=["pendiente", "confirmado", "preparacion"])
            .select_related("customer").prefetch_related("lines")[:8],
            quotes=Quote.objects.filter(status=Quote.Status.SENT).select_related("customer")
            .prefetch_related("lines")[:8],
            leads=Lead.objects.filter(status=Lead.Status.NEW)[:6],
        )
    return render(request, "panel/dashboard.html", context)


@team()
def search(request):
    term = request.GET.get("q", "").strip()
    groups = []
    if len(term) >= 2:
        def add(title, key, qs, text):
            items = [(reverse(f"panel:{key}_detail", args=[o.pk]), text(o), o) for o in qs[:10]]
            if items:
                groups.append((title, items))

        add("Equipos", "equipment", Equipment.objects.select_related("customer").filter(
            Q(code__icontains=term) | Q(name__icontains=term) | Q(serial_number__icontains=term)
        ), lambda e: f"{e.serial_number or 'sin serie'} · {e.customer or 'Inducom'}")
        add("Órdenes de servicio", "service", ServiceOrder.objects.select_related("equipment").filter(
            Q(number__icontains=term) | Q(equipment__code__icontains=term)
        ), lambda o: f"{o.equipment} · {o.get_status_display()}")
        add("Productos", "product", Product.objects.filter(Q(name__icontains=term) | Q(sku__icontains=term)),
            lambda p: p.get_kind_display())
        add("Envíos", "shipment", Shipment.objects.select_related("customer").filter(
            Q(number__icontains=term) | Q(tracking_number__icontains=term)
        ), lambda s: f"{s.customer} · {s.get_status_display()}")
        if request.user.role in OFFICE:
            add("Clientes", "customer", Customer.objects.filter(Q(name__icontains=term) | Q(cuit__icontains=term)),
                lambda c: c.city)
            add("Presupuestos", "quote", Quote.objects.select_related("customer").filter(
                Q(number__icontains=term) | Q(title__icontains=term)
            ), lambda q: f"{q.customer} · {q.get_status_display()}")
            add("Pedidos", "order", Order.objects.select_related("customer").filter(number__icontains=term),
                lambda o: f"{o.customer} · {o.get_status_display()}")
    return render(request, "panel/search.html", {"term": term, "groups": groups})


def _lookup_sources():
    products = Product.objects.filter(active=True)
    open_service = ServiceOrder.objects.exclude(status__in=ServiceOrder.CLOSED).select_related("equipment", "customer")
    by_name = ["name", "sku", "model"]
    return {
        "clientes": (Customer.objects.filter(active=True), ["name", "cuit"], str, OFFICE + TEAM),
        "plantas": (Site.objects.select_related("customer"), ["name", "customer__name"],
                    lambda s: f"{s.name} · {s.customer}", TEAM),
        "equipos": (Equipment.objects.exclude(status="baja").select_related("customer"),
                    ["code", "name", "serial_number", "customer__name"],
                    lambda e: f"{e} · {e.customer or 'Inducom'}", TEAM),
        "productos": (products, by_name, str, OFFICE),
        "serializados": (products.filter(serialized=True), by_name, str, TEAM),
        "repuestos": (products.filter(serialized=False), by_name,
                      lambda p: f"{p} · hay {p.stock.normalize():f}", TEAM),
        "ordenes": (open_service, ["number", "equipment__code", "equipment__name", "customer__name"],
                    lambda o: f"{o.number} · {o.equipment.name} · {o.customer or 'Inducom'}", TEAM),
        "pedidos": (Order.objects.exclude(status__in=["entregado", "cancelado"]).select_related("customer"),
                    ["number", "customer__name"], lambda o: f"{o.number} · {o.customer}", TEAM),
    }


@team()
def lookup(request, source):
    found = _lookup_sources().get(source)
    if not found or request.user.role not in found[3]:
        raise Http404
    qs, fields, label, _ = found
    for word in request.GET.get("q", "").split()[:5]:
        condition = Q()
        for name in fields:
            condition |= Q(**{f"{name}__icontains": word})
        qs = qs.filter(condition)
    results = []
    for obj in qs[:12]:
        item = {"id": obj.pk, "label": label(obj)}
        if isinstance(obj, Product):
            item.update(description=obj.name, unit_price=str(obj.price or ""), vat_rate=str(obj.vat_rate))
        results.append(item)
    return JsonResponse({"results": results})


# --- Clientes ----------------------------------------------------------------


@team(*OFFICE)
def customer_detail(request, pk):
    customer = get_object_or_404(Customer.objects.select_related("seller"), pk=pk)
    return render(request, "panel/customer.html", {
        "customer": customer,
        "equipment": customer.equipment.prefetch_related("schedules__task"),
        "services": customer.service_orders.select_related("equipment")[:15],
        "quotes": customer.quotes.prefetch_related("lines")[:15],
        "orders": customer.orders.prefetch_related("lines", "payments")[:15],
        "shipments": customer.shipments.all()[:10],
        "invite_form": forms.InviteForm(initial={"email": customer.email}),
    })


@team(*OFFICE)
@require_POST
def customer_invite(request, pk):
    customer = get_object_or_404(Customer, pk=pk)
    form = forms.InviteForm(request.POST)
    if form.is_valid():
        run(request, lambda: invite_to_portal(customer, **form.cleaned_data), "Invitación enviada por correo.")
    else:
        _errors(request, form)
    return redirect("panel:customer_detail", pk)


CHILDREN = {"contacto": (Contact, forms.ContactForm, "contacto"), "planta": (Site, forms.SiteForm, "planta")}


@team(*OFFICE)
def customer_child(request, pk, kind, child=None):
    customer = get_object_or_404(Customer, pk=pk)
    model, form_class, label = CHILDREN[kind]
    obj = get_object_or_404(model, pk=child, customer=customer) if child else model(customer=customer)
    back = reverse("panel:customer_detail", args=[pk])
    if request.method == "POST" and "eliminar" in request.POST and child:
        obj.delete()
        messages.success(request, "Registro eliminado.")
        return redirect(back)
    form = form_class(request.POST or None, instance=obj)
    if form.is_valid():
        form.save()
        messages.success(request, "Cambios guardados.")
        return redirect(back)
    return render(request, "panel/form.html", {
        "form": form, "title": f"{'Editar' if child else 'Agregar'} {label} · {customer}", "back": back,
        "inline_delete": bool(child),
    })


# --- Productos y stock ----------------------------------------------------------


@team()
def product_detail(request, pk):
    product = get_object_or_404(Product.objects.with_available().select_related("category", "brand", "maintenance_plan"), pk=pk)
    return render(request, "panel/product.html", {
        "product": product,
        "units": product.units.select_related("customer")[:100],
        "movements": product.movements.select_related("user")[:30],
        "stock_form": forms.StockForm(), "units_form": forms.UnitsForm(), "images_form": forms.ProductImagesForm(),
        "can_edit": request.user.role in OFFICE,
    })


@team()
@require_POST
def product_stock(request, pk):
    product = get_object_or_404(Product, pk=pk)
    form = forms.StockForm(request.POST)
    if form.is_valid():
        data = form.cleaned_data
        run(request, lambda: move_stock(product, data["quantity"], data["reason"], data["reference"], request.user),
            "Movimiento registrado.")
    else:
        _errors(request, form)
    return redirect("panel:product_detail", pk)


@team()
@require_POST
def product_units(request, pk):
    product = get_object_or_404(Product, pk=pk, serialized=True)
    form = forms.UnitsForm(request.POST)
    if not form.is_valid():
        _errors(request, form)
        return redirect("panel:product_detail", pk)
    try:
        with transaction.atomic():
            for serial in form.cleaned_data["serials"]:
                unit = Equipment.objects.create(
                    product=product, name=product.name, kind=product.kind, brand=product.brand, model=product.model,
                    condition=product.condition, serial_number=serial, status=Equipment.Status.AVAILABLE,
                )
                add_event(unit, EquipmentEvent.Kind.CREATED, "Ingreso al stock", user=request.user, visible=False)
    except IntegrityError:
        messages.error(request, "Alguno de esos números de serie ya está registrado. No se cargó ninguna unidad.")
    else:
        messages.success(request, "Unidades registradas, cada una con su código y QR.")
    return redirect("panel:product_detail", pk)


@team(*OFFICE)
@require_POST
def product_images(request, pk):
    product = get_object_or_404(Product, pk=pk)
    if request.POST.get("eliminar", "").isdigit():
        ProductImage.objects.filter(product=product, pk=request.POST["eliminar"]).delete()
        return redirect("panel:product_detail", pk)
    form = forms.ProductImagesForm(request.POST, request.FILES)
    if form.is_valid():
        start = product.images.count()
        for i, image in enumerate(form.cleaned_data["images"]):
            item = ProductImage(product=product, image=image, position=start + i)
            try:
                Image.open(image).verify()
                image.seek(0)
            except Exception:
                messages.error(request, f"{image.name} no es una imagen válida.")
                continue
            item.save()
    else:
        _errors(request, form)
    return redirect("panel:product_detail", pk)


# --- Equipos -------------------------------------------------------------------


@team()
def equipment_detail(request, pk):
    equipment = get_object_or_404(
        Equipment.objects.select_related("customer", "site", "product", "brand", "maintenance_plan", "parent"), pk=pk
    )
    return render(request, "panel/equipment.html", {
        "equipment": equipment,
        "events": equipment.events.select_related("user", "order")[:100],
        "schedules": equipment.schedules.select_related("task"),
        "services": equipment.service_orders.select_related("technician"),
        "attachments": Attachment.objects.filter(order__equipment=equipment).select_related("order"),
        "components": equipment.components.all(),
        "note_form": forms.NoteForm(),
        "qr": qr_data_uri(equipment),
    })


@team()
@require_POST
def equipment_action(request, pk):
    equipment = get_object_or_404(Equipment, pk=pk)
    action = request.POST.get("accion")
    if action == "nota":
        form = forms.NoteForm(request.POST)
        if form.is_valid():
            data = form.cleaned_data
            add_event(equipment, EquipmentEvent.Kind.NOTE, data["title"], data["detail"], request.user, visible=data["visible"])
            messages.success(request, "Nota agregada al historial.")
        else:
            _errors(request, form)
    elif action in ("fuera_servicio", "baja", "reactivar"):
        busy = equipment.service_orders.exclude(status__in=ServiceOrder.CLOSED).exists()
        if busy or equipment.status == Equipment.Status.RESERVED:
            messages.error(request, "El equipo tiene una orden abierta o está reservado en un pedido.")
        else:
            if action == "reactivar":
                equipment.status = Equipment.Status.OPERATIONAL
                workshop.refresh_equipment_status(equipment)
            else:
                equipment.status = action
            equipment.save(update_fields=["status"])
            add_event(equipment, EquipmentEvent.Kind.NOTE, equipment.get_status_display(), user=request.user)
            messages.success(request, "Estado actualizado.")
    return redirect("panel:equipment_detail", pk)


@team()
def equipment_labels(request):
    ids = [int(i) for i in request.GET.getlist("id") if i.isdigit()][:200]
    units = list(Equipment.objects.filter(pk__in=ids).select_related("brand"))
    if not units:
        raise Http404
    return pdf_response("pdf/labels.html", {"units": [(u, qr_data_uri(u)) for u in units]}, "etiquetas")


@team()
def maintenance(request):
    today = timezone.localdate()
    limit = today + timedelta(days=60)
    items = list(active_schedules().filter(next_due__lte=limit))
    return render(request, "panel/maintenance.html", {
        "groups": [
            ("Vencidos", [i for i in items if i.next_due < today]),
            ("Próximos 60 días", [i for i in items if i.next_due >= today]),
        ],
    })


@team()
def plan_form(request, pk=None):
    plan = get_object_or_404(MaintenancePlan, pk=pk) if pk else MaintenancePlan()
    form = forms.PlanForm(request.POST or None, instance=plan)
    formset = forms.PlanTaskFormSet(request.POST or None, instance=plan, prefix="lines")
    if request.method == "POST" and form.is_valid() and formset.is_valid():
        with transaction.atomic():
            formset.instance = form.save()
            formset.save()
            sync_plan(formset.instance)
        messages.success(request, "Plan guardado. Los vencimientos de los equipos asociados se actualizaron.")
        return redirect("panel:plan_list")
    return render(request, "panel/form.html", {
        "form": form, "formset": formset, "formset_title": "Tareas", "add_label": "Agregar tarea",
        "title": f"Editar {plan}" if pk else "Nuevo plan de mantenimiento", "back": reverse("panel:plan_list"),
    })


# --- Órdenes de servicio ----------------------------------------------------------


@team()
def service_create(request):
    initial = {}
    if request.GET.get("equipo", "").isdigit():
        initial["equipment"] = request.GET["equipo"]
    if request.GET.get("tipo") == ServiceOrder.Kind.PREVENTIVE:
        initial.update(kind=ServiceOrder.Kind.PREVENTIVE, reported_issue="Mantenimiento preventivo según plan.")
    form = forms.ServiceCreateForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        order = run(request, lambda: workshop.create_order(form.save(commit=False), request.user), "Orden creada.")
        if order:
            return redirect("panel:service_detail", order.pk)
    return render(request, "panel/form.html", {
        "form": form, "title": "Nueva orden de servicio", "back": reverse("panel:service_list"),
        "hint": "¿El equipo no está registrado? Primero dalo de alta en Equipos para que tenga su código y QR.",
    })


@team()
def service_detail(request, pk):
    order = get_object_or_404(
        ServiceOrder.objects.select_related("equipment__brand", "customer", "technician"), pk=pk
    )
    work_form = forms.ServiceWorkForm(request.POST or None, instance=order)
    if request.method == "POST" and work_form.is_valid():
        def save():
            workshop.lock_open(order)
            work_form.save()

        with transaction.atomic():
            run(request, save, "Orden actualizada.")
        return redirect("panel:service_detail", pk)
    return render(request, "panel/service.html", {
        "order": order, "work_form": work_form,
        "line_form": forms.ServiceLineForm(prefix="line"),
        "status_form": None if order.is_closed else forms.StatusForm(current=order.status),
        "attachment_form": forms.AttachmentForm(), "payment_form": forms.PaymentForm(initial={"amount": max(order.balance, 0)}),
        "quotes": order.quotes.prefetch_related("lines"), "shipments": order.shipments.all(),
        "log": order.log.select_related("user"), "office": request.user.role in OFFICE,
    })


@team()
@require_POST
def service_action(request, pk):
    order = get_object_or_404(ServiceOrder, pk=pk)
    action, user = request.POST.get("accion"), request.user
    if action == "estado":
        form = forms.StatusForm(request.POST, current=order.status)
        if form.is_valid():
            data = form.cleaned_data
            run(request, lambda: workshop.change_status(order, data["status"], user, data["note"], data["notify"]),
                "Estado actualizado.")
        else:
            _errors(request, form)
    elif action == "renglon":
        form = forms.ServiceLineForm(request.POST, prefix="line")
        if form.is_valid():
            run(request, lambda: workshop.add_line(order, form.save(commit=False), user), "Renglón agregado.")
        else:
            _errors(request, form)
    elif action == "quitar_renglon":
        line = get_object_or_404(ServiceLine, pk=request.POST.get("renglon"), order=order)
        run(request, lambda: workshop.remove_line(line, user), "Renglón quitado.")
    elif action == "tareas":
        def save_tasks():
            with transaction.atomic():
                workshop.lock_open(order)
                done = {int(i) for i in request.POST.getlist("tarea") if i.isdigit()}
                order.tasks.filter(pk__in=done).update(done=True)
                order.tasks.exclude(pk__in=done).update(done=False)

        run(request, save_tasks, "Tareas guardadas.")
    elif action == "cargar_tareas":
        def load_tasks():
            with transaction.atomic():
                workshop.lock_open(order)
                if order.tasks.exists():
                    raise BusinessError("La orden ya tiene tareas cargadas.")
                workshop.add_due_tasks(order)

        run(request, load_tasks)
    elif action == "adjuntar":
        form = forms.AttachmentForm(request.POST, request.FILES)
        if form.is_valid():
            data = form.cleaned_data
            for upload in data["files"]:
                Attachment.objects.create(
                    order=order, file=upload, stage=data["stage"], caption=data["caption"], visible=data["visible"]
                )
            messages.success(request, "Soportes agregados.")
        else:
            _errors(request, form)
    elif action == "quitar_adjunto":
        get_object_or_404(Attachment, pk=request.POST.get("adjunto"), order=order).delete()
        messages.success(request, "Soporte eliminado.")
    elif action == "pago" and user.role in OFFICE:
        _payment(request, order)
    return redirect("panel:service_detail", pk)


def _payment(request, target):
    form = forms.PaymentForm(request.POST)
    if form.is_valid():
        run(request, lambda: sales.register_payment(target, form.save(commit=False), request.user), "Pago registrado.")
    else:
        _errors(request, form)


# --- Presupuestos -----------------------------------------------------------------


@team(*OFFICE)
def quote_form(request, pk=None):
    if pk:
        quote = get_object_or_404(Quote, pk=pk)
        if quote.status != Quote.Status.DRAFT:
            messages.error(request, "Sólo se editan los presupuestos en borrador.")
            return redirect("panel:quote_detail", pk)
        initial = {}
    else:
        quote = Quote(author=request.user)
        company = Company.get()
        initial = {
            "valid_until": timezone.localdate() + timedelta(days=company.quote_validity_days),
            "customer": request.GET.get("cliente") if request.GET.get("cliente", "").isdigit() else None,
        }
        if request.GET.get("orden", "").isdigit():
            order = get_object_or_404(ServiceOrder.objects.select_related("equipment"), pk=request.GET["orden"])
            if not order.customer_id:
                messages.error(request, "La orden es de un equipo propio: no lleva presupuesto.")
                return redirect("panel:service_detail", order.pk)
            initial.update(
                service_order=order.pk, customer=order.customer_id,
                title=f"{order.get_kind_display()} de {order.equipment.name} ({order.equipment.code})"[:160],
                notes=order.diagnosis,
            )
    form = forms.QuoteForm(request.POST or None, instance=quote, initial=initial)
    formset = forms.QuoteLineFormSet(request.POST or None, instance=quote, prefix="lines")
    if request.method == "POST" and form.is_valid() and formset.is_valid():
        with transaction.atomic():
            formset.instance = form.save()
            formset.save()
        messages.success(request, "Presupuesto guardado. Revisalo y envialo al cliente.")
        return redirect("panel:quote_detail", formset.instance.pk)
    return render(request, "panel/form.html", {
        "form": form, "formset": formset, "formset_title": "Renglones", "add_label": "Agregar renglón",
        "title": f"Editar {quote}" if pk else "Nuevo presupuesto", "totals": True,
        "back": reverse("panel:quote_detail", args=[pk]) if pk else reverse("panel:quote_list"),
    })


@team(*OFFICE)
def quote_detail(request, pk):
    quote = get_object_or_404(
        Quote.objects.select_related("customer", "service_order__equipment", "author").prefetch_related("lines__product"), pk=pk
    )
    return render(request, "panel/quote.html", {
        "quote": quote, "order": Order.objects.filter(quote=quote).first(),
        "public_url": request.build_absolute_uri(quote.get_absolute_url()),
        "has_emails": bool(quote.customer.notification_emails()),
    })


@team(*OFFICE)
@require_POST
def quote_action(request, pk):
    quote = get_object_or_404(Quote, pk=pk)
    action = request.POST.get("accion")
    if action == "enviar":
        run(request, lambda: workshop.send_quote(quote, request.user), "Presupuesto enviado.")
    elif action in ("aprobar", "rechazar"):
        run(request, lambda: workshop.answer_quote(
            quote, action == "aprobar", str(request.user), "Respuesta registrada por el equipo de Inducom."
        ), "Respuesta registrada.")
    elif action == "reabrir" and quote.status in (Quote.Status.SENT, Quote.Status.EXPIRED, Quote.Status.REJECTED):
        Quote.objects.filter(pk=pk).update(status=Quote.Status.DRAFT)
        messages.success(request, "Volvió a borrador: ya podés editarlo.")
    elif action == "importar":
        if run(request, lambda: workshop.import_quote_lines(quote, request.user), "Renglones cargados en la orden."):
            return redirect("panel:service_detail", quote.service_order_id)
    elif action == "pedido":
        order = run(request, lambda: sales.order_from_quote(quote, request.user), "Pedido creado.")
        if order:
            return redirect("panel:order_detail", order.pk)
    return redirect("panel:quote_detail", pk)


# --- Pedidos ------------------------------------------------------------------------


@team(*OFFICE)
def order_detail(request, pk):
    order = get_object_or_404(
        Order.objects.select_related("customer", "quote", "user").prefetch_related("lines__product", "lines__units", "payments"),
        pk=pk,
    )
    S = Order.Status
    steps = {S.PENDING: [S.CONFIRMED], S.CONFIRMED: [S.PREPARING], S.PREPARING: [S.SHIPPED, S.DELIVERED], S.SHIPPED: [S.DELIVERED]}
    if order.delivery == Order.Delivery.PICKUP:
        steps[S.PREPARING] = [S.DELIVERED]
    return render(request, "panel/order.html", {
        "order": order, "next_steps": steps.get(order.status, []), "shipments": order.shipments.all(),
        "payment_form": forms.PaymentForm(initial={"amount": max(order.balance, 0)}),
        "charge_form": forms.ChargeForm(initial={"description": "Flete"}, prefix="cargo"),
    })


@team(*OFFICE)
@require_POST
def order_action(request, pk):
    order = get_object_or_404(Order, pk=pk)
    action = request.POST.get("accion")
    if action == "estado" and request.POST.get("status") in Order.Status.values:
        run(request, lambda: sales.set_status(order, request.POST["status"], request.user), "Pedido actualizado.")
    elif action == "pago":
        _payment(request, order)
    elif action == "cargo":
        form = forms.ChargeForm(request.POST, prefix="cargo")
        if form.is_valid():
            run(request, lambda: sales.add_charge(order, form.save(commit=False)), "Cargo agregado.")
        else:
            _errors(request, form)
    return redirect("panel:order_detail", pk)


# --- Envíos --------------------------------------------------------------------------


@team()
def shipment_form(request, pk=None):
    shipment = get_object_or_404(Shipment, pk=pk) if pk else None
    initial = {}
    if not pk:
        source = None
        if request.GET.get("pedido", "").isdigit():
            source = get_object_or_404(Order, pk=request.GET["pedido"])
            initial.update(order=source.pk, address=source.shipping_address,
                           contents="\n".join(f"{l.quantity.normalize():f} × {l}" for l in source.lines.filter(product__isnull=False)))
        elif request.GET.get("orden", "").isdigit():
            source = get_object_or_404(ServiceOrder.objects.select_related("equipment", "customer"), pk=request.GET["orden"])
            incoming = source.status == ServiceOrder.Status.REQUESTED
            initial.update(service_order=source.pk, contents=str(source.equipment),
                           direction=Shipment.Direction.IN if incoming else Shipment.Direction.OUT,
                           address=source.customer.full_address if source.customer else "")
        if source:
            initial["customer"] = source.customer_id
    form = forms.ShipmentForm(request.POST or None, instance=shipment, initial=initial)
    if request.method == "POST" and form.is_valid():
        if pk:
            form.save()
            messages.success(request, "Cambios guardados.")
            return redirect("panel:shipment_detail", pk)
        created = run(request, lambda: shipping.create_shipment(form.save(commit=False), request.user), "Envío creado.")
        if created:
            return redirect("panel:shipment_detail", created.pk)
    return render(request, "panel/form.html", {
        "form": form, "title": f"Editar {shipment}" if pk else "Nuevo envío",
        "back": reverse("panel:shipment_detail", args=[pk]) if pk else reverse("panel:shipment_list"),
    })


@team()
def shipment_detail(request, pk):
    shipment = get_object_or_404(Shipment.objects.select_related("customer", "order", "service_order", "carrier"), pk=pk)
    form = forms.ShipmentEventForm(request.POST or None)
    if request.method == "POST":
        if form.is_valid():
            run(request, lambda: shipping.add_event(shipment, user=request.user, **form.cleaned_data), "Seguimiento actualizado.")
            return redirect("panel:shipment_detail", pk)
    return render(request, "panel/shipment.html", {
        "shipment": shipment, "form": form, "events": shipment.events.select_related("user"), "units": shipment.equipment,
        "public_url": request.build_absolute_uri(shipment.get_absolute_url()),
    })


# --- Otros ------------------------------------------------------------------------------


@team(*OFFICE)
def lead_detail(request, pk):
    lead = get_object_or_404(Lead, pk=pk)
    form = forms.LeadForm(request.POST or None, instance=lead)
    if form.is_valid():
        form.save()
        messages.success(request, "Consulta actualizada.")
        return redirect("panel:lead_list")
    return render(request, "panel/lead.html", {"lead": lead, "form": form})


@team(ADMIN)
def company(request):
    form = forms.CompanyForm(request.POST or None, instance=Company.get())
    if form.is_valid():
        form.save()
        messages.success(request, "Datos de la empresa guardados.")
        return redirect("panel:company")
    return render(request, "panel/form.html", {
        "form": form, "title": "Datos de la empresa", "back": reverse("panel:dashboard"),
        "hint": "Se usan en el sitio, los correos, los presupuestos y las órdenes impresas.",
    })
