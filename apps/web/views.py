import base64
import io
import logging
import re

from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.core.paginator import Paginator
from django.db import connection
from django.db.models import Count, Q
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from PIL import Image, ImageOps

from apps.catalog.models import Brand, Category, Product
from apps.core.access import BILLING, OFFICE, TECH, customer_required, run
from apps.core.models import Lead
from apps.core.pdf import pdf_response
from apps.core.services import notify_team
from apps.customers.services import register_customer
from apps.equipment.models import Equipment, EquipmentEvent
from apps.equipment.qr import qr_data_uri
from apps.sales import mercadopago
from apps.sales.models import Order
from apps.sales.services import place_cart_order
from apps.shipping import freight
from apps.shipping.models import Shipment
from apps.workshop import services as workshop
from apps.workshop.models import Attachment, Quote, ServiceOrder

from .cart import Cart
from .forms import AnswerForm, CheckoutForm, ContactForm, RegisterForm

log = logging.getLogger(__name__)
PAYMENT_ID = re.compile(r"[0-9]{1,20}")


def healthz(request):
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")
    return HttpResponse("ok", content_type="text/plain")


def robots(request):
    lines = ["User-agent: *", "Disallow: /panel/", "Disallow: /mi-cuenta/", "Disallow: /e/",
             "Disallow: /presupuesto/", "Disallow: /envio/"]
    return HttpResponse("\n".join(lines), content_type="text/plain")


def _client_ip(request):
    return request.META.get("HTTP_X_FORWARDED_FOR", "").split(",")[-1].strip() or request.META.get("REMOTE_ADDR", "")


def home(request):
    form = ContactForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        key = f"lead:{_client_ip(request)}".replace(" ", "")
        count = cache.get(key, 0)
        if count >= 5:
            messages.error(request, "Recibimos varias consultas seguidas desde tu conexión. Probá más tarde.")
            return redirect(reverse("home") + "#contacto")
        if not form.is_spam:
            cache.set(key, count + 1, 3600)
            lead = form.save()
            notify_team(f"Nueva consulta: {lead}", lead.message[:500], reverse("panel:lead_detail", args=[lead.pk]))
        messages.success(request, "Recibimos tu consulta. Te respondemos a la brevedad.")
        return redirect(reverse("home") + "#contacto")
    if request.method == "GET":
        initial = {}
        if request.GET.get("motivo") in Lead.Topic.values:
            initial["topic"] = request.GET["motivo"]
        product = Product.objects.published().filter(slug=request.GET.get("producto", "")).first()
        if product:
            initial.update(topic=Lead.Topic.BUY, message=f"Quiero una cotización de {product.name} (código {product.sku}).")
        form = ContactForm(initial=initial)
    products = Product.objects.published().with_available().select_related("category", "brand").prefetch_related("images")
    return render(request, "web/home.html", {
        "form": form,
        "featured": products.filter(featured=True)[:4] or products[:4],
        "categories": Category.objects.annotate(
            n=Count("products", filter=Q(products__published=True, products__active=True))
        ).filter(n__gt=0).order_by("position", "name"),
    })


def shop(request, slug=None):
    category = get_object_or_404(Category, slug=slug) if slug else None
    products = Product.objects.published().with_available().select_related("category", "brand").prefetch_related("images")
    if category:
        products = products.filter(category=category)
    term = request.GET.get("q", "").strip()
    if term:
        products = products.filter(
            Q(name__icontains=term) | Q(sku__icontains=term) | Q(brand__name__icontains=term)
            | Q(model__icontains=term) | Q(summary__icontains=term)
        )
    condition, kind = request.GET.get("condicion", ""), request.GET.get("tipo", "")
    brand = request.GET.get("marca", "")
    if condition in Product.Condition.values:
        products = products.filter(condition=condition)
    if kind in Product.Kind.values:
        products = products.filter(kind=kind)
    if brand.isdigit():
        products = products.filter(brand_id=brand)
    if request.GET.get("stock") == "1":
        products = products.filter(available__gt=0)
    sorts = {"precio": "price", "-precio": "-price", "nuevos": "-created_at"}
    sort = request.GET.get("orden", "")
    products = products.order_by(sorts.get(sort, "name"), "id")
    return render(request, "shop/list.html", {
        "page": Paginator(products, 24).get_page(request.GET.get("page")), "category": category, "term": term,
        "condition": condition, "kind": kind, "brand": brand, "sort": sort, "in_stock": request.GET.get("stock") == "1",
        "categories": Category.objects.filter(products__published=True, products__active=True).distinct(),
        "brands": Brand.objects.filter(products__published=True, products__active=True).distinct(),
        "conditions": Product.Condition.choices, "kinds": Product.Kind.choices,
    })


def product(request, slug):
    item = get_object_or_404(
        Product.objects.published().with_available().select_related("category", "brand", "maintenance_plan")
        .prefetch_related("images"), slug=slug,
    )
    related = Product.objects.published().with_available().select_related("category", "brand").prefetch_related("images")
    return render(request, "shop/product.html", {
        "product": item,
        "spares": related.filter(compatible_with=item)[:4],
        "machines": item.compatible_with.published(),
    })


@require_POST
def cart_update(request):
    item = get_object_or_404(Product.objects.published(), pk=request.POST.get("producto"), price__isnull=False)
    try:
        quantity = int(request.POST.get("cantidad", 1))
    except ValueError:
        quantity = 1
    cart = Cart(request)
    if request.POST.get("modo") == "fijar":
        cart.set(item.pk, quantity)
    else:
        cart.add(item.pk, max(quantity, 1))
        messages.success(request, f"Agregamos {item.name} al carrito.")
    return redirect("cart")


def cart(request):
    lines = Cart(request).lines()
    return render(request, "shop/cart.html", {
        "lines": lines, "total": sum(r["line"].total for r in lines), "net": sum(r["line"].net for r in lines),
        "blocked": any(r["short"] for r in lines),
    })


@login_required
def checkout(request):
    if request.user.is_team or not request.user.customer:
        messages.error(request, "Para comprar en la tienda ingresá con una cuenta de cliente.")
        return redirect("cart")
    basket = Cart(request)
    lines = basket.lines()
    if not lines:
        return redirect("cart")
    customer = request.user.customer
    form = CheckoutForm(request.POST or None, initial={
        "shipping_address": customer.full_address, "contact_phone": request.user.phone or customer.phone,
    })
    if request.method == "POST" and form.is_valid():
        order = form.save(commit=False)
        order.customer, order.user = customer, request.user
        placed = run(request, lambda: place_cart_order(
            order, [(r["product"], r["line"].quantity) for r in lines], request.user
        ))
        if not placed:
            return redirect("cart")
        basket.clear()
        messages.success(request, f"¡Listo! Registramos tu pedido {placed.number}.")
        if placed.payment_method == Order.PaymentMethod.ONLINE:
            return _go_to_payment(request, placed)
        return redirect("portal_order_detail", placed.pk)
    return render(request, "shop/checkout.html", {
        "form": form, "lines": lines, "total": sum(r["line"].total for r in lines), "freight": freight.estimate(customer),
    })


def _document_url(target):
    name = "portal_order_detail" if isinstance(target, Order) else "portal_service_detail"
    return reverse(name, args=[target.pk])


def _go_to_payment(request, target):
    try:
        link = run(request, lambda: mercadopago.payment_link(target))
    except mercadopago.GatewayError as exc:
        log.error("Mercado Pago: %s", exc)
        messages.error(request, "No pudimos abrir Mercado Pago. Probá de nuevo en unos minutos con el botón de pago.")
        link = None
    return redirect(link or _document_url(target))


@require_POST
@customer_required
def pay(request, kind, pk):
    model = mercadopago.KINDS.get(kind)
    if model is None:
        raise Http404
    return _go_to_payment(request, get_object_or_404(model, pk=pk, customer=request.user.customer))


@customer_required
def payment_return(request):
    """Vuelta desde Mercado Pago. El estado se consulta en la API, no se lee de la URL."""
    payment_id = request.GET.get("payment_id", "")
    if not mercadopago.enabled() or not PAYMENT_ID.fullmatch(payment_id):
        messages.error(request, "El pago no se completó.")
        return redirect("portal_orders")
    try:
        target, status = mercadopago.sync_payment(payment_id)
    except mercadopago.GatewayError as exc:
        log.error("Mercado Pago: %s", exc)
        target, status = None, "in_process"
    if status == "approved":
        messages.success(request, "Recibimos tu pago. ¡Gracias!")
    elif status in ("pending", "in_process", "authorized", "in_mediation"):
        messages.success(request, "Tu pago está en proceso. Te avisamos cuando se acredite.")
    else:
        messages.error(request, "Mercado Pago no aprobó el pago. Podés intentar de nuevo con otro medio.")
    if target is None or target.customer_id != request.user.customer_id:
        return redirect("portal_orders")
    return redirect(_document_url(target))


@csrf_exempt
@require_POST
def payment_webhook(request):
    """Aviso de Mercado Pago. Todo lo que no sea 200 hace que lo reintenten."""
    if not mercadopago.enabled():
        return HttpResponse(status=404)
    payment_id = request.GET.get("data.id", "")
    if not mercadopago.valid_signature(request.headers, payment_id):
        return HttpResponse(status=401)
    if request.GET.get("type") != "payment" or not PAYMENT_ID.fullmatch(payment_id):
        return HttpResponse("ignorado")
    try:
        mercadopago.sync_payment(payment_id)
    except mercadopago.GatewayError as exc:
        if exc.status == 404:  # por ejemplo, el simulador del panel de Mercado Pago
            return HttpResponse("pago inexistente")
        log.error("Mercado Pago: %s", exc)
        return HttpResponse(status=502)
    return HttpResponse("ok")


def register(request):
    if request.user.is_authenticated:
        return redirect("after_login")
    form = RegisterForm(request.POST or None)
    target = request.POST.get("next") or request.GET.get("next", "")
    if request.method == "POST" and form.is_valid():
        login(request, register_customer(form.cleaned_data))
        if url_has_allowed_host_and_scheme(target, {request.get_host()}, request.is_secure()):
            return redirect(target)
        return redirect("portal_home")
    return render(request, "registration/register.html", {"form": form, "next": target})


@login_required
def after_login(request):
    return redirect("panel:dashboard" if request.user.is_team else "portal_home")


def equipment_public(request, uid):
    """Destino del QR. Muestra la identidad del equipo y el estado de su
    mantenimiento, sin revelar a quién pertenece ni los trabajos realizados."""
    equipment = get_object_or_404(Equipment.objects.select_related("brand"), uid=uid)
    user = request.user
    link = ""
    if user.is_authenticated:
        if user.role == TECH:
            return redirect("taller:equipment", equipment.pk)
        if user.role in OFFICE:
            link = reverse("panel:equipment_detail", args=[equipment.pk])
        elif equipment.customer_id and user.customer_id == equipment.customer_id:
            link = reverse("portal_equipment_detail", args=[equipment.pk])
    return render(request, "web/equipment.html", {
        "equipment": equipment, "link": link, "qr": qr_data_uri(equipment),
        "next": equipment.next_maintenance,
        "last": equipment.events.filter(kind=EquipmentEvent.Kind.MAINTENANCE).first(),
    })


def quote_public(request, token):
    quote = get_object_or_404(
        Quote.objects.select_related("customer", "service_order__equipment").prefetch_related("lines")
        .exclude(status=Quote.Status.DRAFT), token=token,
    )
    form = AnswerForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        approve = request.POST.get("respuesta") == "aprobar"
        run(request, lambda: workshop.answer_quote(quote, approve, form.cleaned_data["name"], form.cleaned_data["note"]),
            "Gracias, registramos tu respuesta.")
        return redirect(quote.get_absolute_url())
    return render(request, "web/quote.html", {"quote": quote, "form": form})


def quote_pdf(request, token):
    quote = get_object_or_404(
        Quote.objects.select_related("customer", "service_order__equipment").prefetch_related("lines"), token=token
    )
    if quote.status == Quote.Status.DRAFT and not (request.user.is_authenticated and request.user.role in OFFICE):
        raise Http404
    return pdf_response("pdf/quote.html", {"quote": quote}, quote.number)


def shipment_public(request, token):
    shipment = get_object_or_404(Shipment.objects.select_related("carrier"), token=token)
    return render(request, "web/shipment.html", {"shipment": shipment, "events": shipment.events.all()})


@login_required
def service_pdf(request, pk):
    order = _visible_order(request.user, pk)
    images = []
    if request.GET.get("fotos") != "0":
        for item in order.attachments.filter(visible=True):
            if not item.is_image or len(images) >= 12:
                continue
            try:
                with item.file.open() as handle:
                    picture = ImageOps.exif_transpose(Image.open(handle)).convert("RGB")
                picture.thumbnail((900, 900))
                buffer = io.BytesIO()
                picture.save(buffer, "JPEG", quality=78)
            except Exception:  # un archivo dañado no debe impedir emitir la orden
                continue
            images.append((item, "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode()))
    return pdf_response(
        "pdf/service.html", {"order": order, "qr": qr_data_uri(order.equipment), "images": images}, order.number
    )


def _visible_order(user, pk):
    orders = ServiceOrder.objects.select_related("equipment__brand", "customer", "technician").prefetch_related(
        "lines", "tasks"
    )
    if user.role not in BILLING:  # el técnico no ve importes: tiene la orden en su aplicación
        orders = orders.filter(customer_id=user.customer_id, customer__isnull=False)
    return get_object_or_404(orders, pk=pk)


@login_required
def attachment(request, uid):
    item = get_object_or_404(Attachment.objects.select_related("order"), uid=uid)
    user = request.user
    if not user.is_team and not (item.visible and user.customer_id and item.order.customer_id == user.customer_id):
        raise Http404
    try:
        response = FileResponse(item.file.open())
    except FileNotFoundError:
        raise Http404 from None
    response["Cache-Control"] = "private, max-age=3600"
    return response


@require_POST
@login_required
def notifications_read(request):
    request.user.notifications.filter(read_at=None).update(read_at=timezone.now())
    return redirect("notifications")


@login_required
def notifications(request):
    page = Paginator(request.user.notifications.all(), 40).get_page(request.GET.get("page"))
    return render(request, "portal/notifications.html", {
        "page": page, "base": "taller/base.html" if request.user.role == TECH
        else "panel/base.html" if request.user.is_team else "portal/base.html",
    })
