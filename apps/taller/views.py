"""Aplicación del técnico: ingresos y mantenimiento de equipos, sin importes.

Se instala en el teléfono (PWA). Los formularios se mandan por fetch con una clave
única: si no hay señal quedan en el teléfono y se reenvían, y la clave evita
que un reenvío se procese dos veces.
"""

import hashlib
import json
import uuid
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.contrib import messages
from django.db import transaction
from django.db.models import Q
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.templatetags.static import static
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from apps.catalog.models import Product
from apps.core.access import TECH, WORKSHOP, team
from apps.core.models import Submission
from apps.core.pdf import pdf_response
from apps.core.services import BusinessError, notify_team
from apps.customers.models import Customer
from apps.equipment.models import Equipment, EquipmentEvent
from apps.equipment.qr import qr_data_uri
from apps.equipment.services import active_schedules, add_event, sync_schedules
from apps.workshop import services as workshop
from apps.workshop.models import Attachment, ServiceLine, ServiceOrder

from . import forms

technician = team(*WORKSHOP)
S = ServiceOrder.Status


def _submit(request, form, action, success):
    """Procesa un envío una sola vez. `action` devuelve la URL a la que ir."""
    is_fetch = request.headers.get("X-Taller") == "1"
    try:
        key = uuid.UUID(request.POST.get("clave", ""))
    except ValueError:
        key = uuid.uuid4()
    if not form.is_valid():
        # Un reenvío de algo ya guardado puede dejar de ser válido (p. ej. la serie ya existe)
        done = Submission.objects.filter(key=key, user=request.user).first()
        if done and is_fetch:
            return JsonResponse({"url": done.url, "message": success})
        errors = [
            f"{form.fields[name].label}: {' '.join(items)}" if name in form.fields else " ".join(items)
            for name, items in form.errors.items()
        ]
        return JsonResponse({"errors": errors}, status=422) if is_fetch else None
    try:
        with transaction.atomic():
            done, created = Submission.objects.get_or_create(key=key, defaults={"user": request.user})
            if created:
                done.url = action(form.cleaned_data)
                done.save(update_fields=["url"])
            elif done.user_id != request.user.pk:
                raise BusinessError("Este envío pertenece a otro usuario.")
    except BusinessError as exc:
        if is_fetch:
            return JsonResponse({"errors": [str(exc)]}, status=422)
        messages.error(request, str(exc))
        return None
    if is_fetch:
        return JsonResponse({"url": done.url, "message": success})
    messages.success(request, success)
    return redirect(done.url)


def _attach(order, files, stage):
    for upload in files:
        if upload:
            Attachment.objects.create(order=order, file=upload, stage=stage)


def _open_orders():
    return ServiceOrder.objects.exclude(status__in=ServiceOrder.CLOSED).select_related(
        "equipment", "customer", "technician"
    )


RANK = {"urgente": 0, "alta": 1, "normal": 2}


def _by_urgency(orders):
    return sorted(orders, key=lambda o: (RANK[o.priority], not o.is_late, o.id))


@technician
def home(request):
    orders = _by_urgency(_open_orders().filter(Q(technician=request.user) | Q(technician=None)))
    today = timezone.localdate()
    return render(request, "taller/home.html", {
        "mine": [o for o in orders if o.technician_id], "free": [o for o in orders if not o.technician_id],
        "due": active_schedules().filter(next_due__lte=today + timedelta(days=7))[:5],
    })


@technician
def orders(request):
    term = request.GET.get("q", "").strip()
    qs = _open_orders()
    if term:
        qs = ServiceOrder.objects.select_related("equipment", "customer", "technician").filter(
            Q(number__icontains=term) | Q(equipment__code__icontains=term) | Q(equipment__name__icontains=term)
            | Q(equipment__serial_number__icontains=term) | Q(customer__name__icontains=term)
        )
    return render(request, "taller/orders.html", {"orders": _by_urgency(qs[:80]), "term": term})


@technician
def intake(request):
    initial = {}
    if request.GET.get("equipo", "").isdigit():
        initial["equipment"] = request.GET["equipo"]
    if request.GET.get("tipo") == ServiceOrder.Kind.PREVENTIVE:
        initial.update(kind=ServiceOrder.Kind.PREVENTIVE, reported_issue="Mantenimiento preventivo según plan.")
    form = forms.IntakeForm(request.POST or None, request.FILES or None, initial=initial)

    def save(data):
        equipment = data["equipment"] or _register(data, request.user)
        order = workshop.receive_equipment(ServiceOrder(
            equipment=equipment, kind=data["kind"], priority=data["priority"], reported_issue=data["reported_issue"],
            accessories=data["accessories"], technician=request.user if request.user.role == TECH else None,
        ), request.user)
        _attach(order, data["photos"], Attachment.Stage.BEFORE)
        return reverse("taller:order", args=[order.pk])

    if request.method == "POST":
        response = _submit(request, form, save, "Ingreso registrado.")
        if response:
            return response
    return render(request, "taller/intake.html", {"form": form})


def _register(data, user):
    customer = data["customer"]
    if data["new_customer"]:
        customer = Customer.objects.create(name=data["new_customer"], phone=data["new_customer_phone"])
        notify_team(
            f"Cliente nuevo cargado en el taller: {customer}", "Completá su CUIT, correo y dirección.",
            reverse("panel:customer_detail", args=[customer.pk]),
        )
    equipment = Equipment.objects.create(
        name=data["name"], kind=data["equipment_kind"] or Product.Kind.TOOL, brand=data["brand"], model=data["model"],
        serial_number=data["serial_number"], customer=customer, maintenance_plan=data["plan"],
        condition=Product.Condition.NEW,
    )
    add_event(equipment, EquipmentEvent.Kind.CREATED, "Equipo registrado", user=user)
    sync_schedules(equipment)
    return equipment


@technician
def order(request, pk):
    item = get_object_or_404(ServiceOrder.objects.select_related("equipment__brand", "customer", "technician"), pk=pk)
    form = forms.WorkForm(request.POST or None, request.FILES or None, order=item)

    def save(data):
        current = workshop.lock_open(item)
        for name in form.TEXTS:
            new, before, now = (t.replace("\r\n", "\n").strip() for t in (
                data[name], data[f"antes_{name}"], getattr(current, name)
            ))
            if new in (before, now):
                continue
            if before != now:
                raise BusinessError(
                    f"Otra persona cambió «{form.fields[name].label}» mientras tanto. Abrí la orden y agregá lo tuyo."
                )
            setattr(current, name, new)
        if request.user.role == TECH and not current.technician_id:
            current.technician = request.user
        current.save()
        if "con_tareas" in request.POST:
            done = [int(i) for i in request.POST.getlist("tarea") if i.isdigit()]
            current.tasks.filter(pk__in=done).update(done=True)
            current.tasks.exclude(pk__in=done).update(done=False)
        _attach(current, data["photos"], data["stage"] or Attachment.Stage.DURING)
        if data["status"]:
            workshop.change_status(current, data["status"], request.user, data["note"])
        return reverse("taller:order", args=[pk])

    if request.method == "POST":
        response = _submit(request, form, save, "Orden actualizada.")
        if response:
            return response
    return render(request, "taller/order.html", {
        "order": item, "form": form, "part_form": forms.PartForm(), "log": item.log.select_related("user"),
        "waiting": item.status == S.WAIT_APPROVAL,
    })


@technician
@require_POST
def order_part(request, pk):
    item = get_object_or_404(ServiceOrder, pk=pk)
    form = forms.PartForm(request.POST)

    def save(data):
        product = data["product"]
        # El precio lo pone el catálogo; garantías y equipos propios no se cobran
        free = item.kind == ServiceOrder.Kind.WARRANTY or not item.customer_id
        workshop.add_line(item, ServiceLine(
            product=product, description=product.name, quantity=data["quantity"],
            unit_price=Decimal(0) if free else product.price or Decimal(0), vat_rate=product.vat_rate,
        ), request.user)
        return reverse("taller:order", args=[pk])

    return _submit(request, form, save, "Repuesto cargado y descontado del stock.") or redirect("taller:order", pk)


@technician
def equipment(request, pk):
    item = get_object_or_404(Equipment.objects.select_related("customer", "site", "brand", "maintenance_plan"), pk=pk)
    form = forms.PlanForm(request.POST or None, initial={"plan": item.maintenance_plan_id})

    def save(data):
        current = Equipment.objects.select_for_update().get(pk=pk)
        current.maintenance_plan = data["plan"]
        current.save(update_fields=["maintenance_plan"])
        sync_schedules(current)
        return reverse("taller:equipment", args=[pk])

    if request.method == "POST":
        response = _submit(request, form, save, "Plan actualizado.")
        if response:
            return response
    services = list(item.service_orders.all()[:20])
    return render(request, "taller/equipment.html", {
        "equipment": item, "form": form, "schedules": item.schedules.select_related("task"),
        "services": services, "current": next((o for o in services if not o.is_closed), None),
        "events": item.events.select_related("user")[:30],
    })


@technician
def label(request, pk):
    item = get_object_or_404(Equipment.objects.select_related("brand"), pk=pk)
    return pdf_response("pdf/labels.html", {"units": [(item, qr_data_uri(item))]}, f"etiqueta-{item.code}")


@technician
def scanned(request, uid):
    return redirect("taller:equipment", get_object_or_404(Equipment, uid=uid).pk)


@technician
def maintenance(request):
    today = timezone.localdate()
    items = list(active_schedules().filter(next_due__lte=today + timedelta(days=60)))
    groups = {}
    for item in items:
        groups.setdefault(item.equipment, []).append(item)
    return render(request, "taller/maintenance.html", {
        "late": [(e, s) for e, s in groups.items() if s[0].next_due < today],
        "next": [(e, s) for e, s in groups.items() if s[0].next_due >= today],
    })


# --- Búsqueda y datos para trabajar sin conexión -------------------------------------


def _sources():
    return {
        "equipos": (
            Equipment.objects.exclude(status=Equipment.Status.RETIRED).select_related("customer"),
            ["code", "name", "serial_number", "customer__name"],
            lambda e: " · ".join(filter(None, [e.code, e.name, e.serial_number, str(e.customer or "Inducom")])),
        ),
        "clientes": (Customer.objects.filter(active=True), ["name", "cuit"], str),
        "repuestos": (
            Product.objects.filter(active=True, serialized=False), ["name", "sku", "model"],
            lambda p: f"{p} · hay {p.stock.normalize():f}",
        ),
    }


@technician
def lookup(request, source):
    if source not in _sources():
        raise Http404
    qs, fields, text = _sources()[source]
    for word in request.GET.get("q", "").split()[:5]:
        condition = Q()
        for name in fields:
            condition |= Q(**{f"{name}__icontains": word})
        qs = qs.filter(condition)
    return JsonResponse({"results": [{"id": o.pk, "label": text(o)} for o in qs[:12]]})


@technician
def offline_data(request):
    """Lo mínimo para buscar sin señal: nombres y códigos, sin importes ni datos de contacto."""
    data = {}
    for source, (qs, _, text) in _sources().items():
        data[source] = [{"id": o.pk, "label": text(o)} for o in qs[:5000]]
    data["qr"] = {str(uid): pk for uid, pk in Equipment.objects.values_list("uid", "pk")[:5000]}
    return JsonResponse(data)


def offline(request):
    return render(request, "taller/offline.html")


def manifest(request):
    icon = "img/taller-{}.png".format
    return JsonResponse({
        "id": "/taller/", "name": "Inducom Taller", "short_name": "Taller", "lang": "es-AR",
        "description": "Ingreso y mantenimiento de equipos.",
        "start_url": reverse("taller:home"), "scope": "/", "display": "standalone",
        "background_color": "#13262e", "theme_color": "#13262e",
        "icons": [
            {"src": static(icon("192")), "sizes": "192x192", "type": "image/png"},
            {"src": static(icon("512")), "sizes": "512x512", "type": "image/png"},
            {"src": static(icon("maskable")), "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
        ],
        "shortcuts": [{"name": "Ingresar equipo", "url": reverse("taller:intake")}],
    }, content_type="application/manifest+json")


SHELL = ["css/app.css", "css/taller.css", "js/app.js", "js/taller.js", "js/jsQR.js", "img/favicon.svg",
         "fonts/barlow-latin-400-normal.woff2", "fonts/barlow-latin-600-normal.woff2",
         "fonts/barlow-condensed-latin-700-normal.woff2"]


@never_cache
def service_worker(request):
    urls = [static(name) for name in SHELL]
    config = {
        "shell": urls + [reverse("taller:offline")], "offline": reverse("taller:offline"),
        "data": reverse("taller:data"), "search": reverse("taller:lookup", args=["x"])[:-2], "home": reverse("taller:home"),
        # Con nombres de archivo versionados alcanza con el caché; en desarrollo se prefiere la red
        "hashed": not settings.DEBUG,
        "version": hashlib.sha256("".join(urls).encode()).hexdigest()[:12],
    }
    return render(request, "taller/sw.js", {"config": json.dumps(config)}, content_type="text/javascript")
