from django import forms
from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render

from apps.core.access import customer_required, run
from apps.core.forms import StyledMixin
from apps.customers.models import Customer
from apps.equipment.models import Equipment
from apps.equipment.services import active_schedules
from apps.equipment.qr import qr_data_uri
from apps.shipping import freight
from apps.workshop import services as workshop
from apps.workshop.models import Attachment, Quote, ServiceOrder


class RequestForm(StyledMixin, forms.ModelForm):
    class Meta:
        model = ServiceOrder
        fields = ["equipment", "kind", "priority", "reported_issue"]
        labels = {"reported_issue": "¿Qué necesita el equipo?"}

    def __init__(self, *args, customer, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["equipment"].queryset = customer.equipment.exclude(status=Equipment.Status.RETIRED)
        self.fields["kind"].choices = [
            c for c in ServiceOrder.Kind.choices if c[0] != ServiceOrder.Kind.REFURBISH
        ]


class ProfileForm(StyledMixin, forms.ModelForm):
    class Meta:
        model = Customer
        fields = ["cuit", "email", "phone", "address", "city", "province", "postal_code", "receives_notifications"]


@customer_required
def home(request):
    customer = request.user.customer
    return render(request, "portal/home.html", {
        "customer": customer,
        "due": active_schedules().filter(equipment__customer=customer)[:6],
        "services": customer.service_orders.exclude(status__in=ServiceOrder.CLOSED).select_related("equipment"),
        "quotes": customer.quotes.filter(status=Quote.Status.SENT).prefetch_related("lines"),
        "orders": customer.orders.exclude(status__in=["entregado", "cancelado"]).prefetch_related("lines"),
        "count": customer.equipment.count(),
    })


@customer_required
def equipment_list(request):
    items = request.user.customer.equipment.select_related("site").prefetch_related("schedules__task")
    term = request.GET.get("q", "").strip().lower()
    if term:
        items = [e for e in items if term in f"{e.code} {e.name} {e.serial_number} {e.site or ''}".lower()]
    return render(request, "portal/equipment_list.html", {"items": items, "term": term})


@customer_required
def equipment_detail(request, pk):
    equipment = get_object_or_404(
        request.user.customer.equipment.select_related("brand", "site", "maintenance_plan"), pk=pk
    )
    # Si la unidad tuvo otro dueño, este cliente sólo ve la historia que le corresponde.
    orders = equipment.service_orders.filter(customer=request.user.customer)
    events = equipment.events.filter(visible=True).select_related("order")
    return render(request, "portal/equipment.html", {
        "equipment": equipment, "schedules": equipment.schedules.select_related("task"),
        "events": [e for e in events if e.order is None or e.order.customer_id == request.user.customer_id],
        "services": orders, "qr": qr_data_uri(equipment),
        "attachments": Attachment.objects.filter(order__in=orders, visible=True).select_related("order"),
    })


@customer_required
def service_list(request):
    return render(request, "portal/service_list.html", {
        "items": request.user.customer.service_orders.select_related("equipment"),
    })


@customer_required
def service_request(request):
    customer = request.user.customer
    form = RequestForm(request.POST or None, customer=customer, initial={"equipment": request.GET.get("equipo")})
    if request.method == "POST" and form.is_valid():
        order = run(
            request,
            lambda: workshop.create_order(form.save(commit=False), request.user, ServiceOrder.Status.REQUESTED),
            "Recibimos tu pedido de service. Te contactamos para coordinar.",
        )
        if order:
            return redirect("portal_service_detail", order.pk)
    return render(request, "portal/service_request.html", {
        "form": form, "has_equipment": customer.equipment.exists(), "freight": freight.estimate(customer),
    })


@customer_required
def service_detail(request, pk):
    order = get_object_or_404(
        request.user.customer.service_orders.select_related("equipment", "technician"), pk=pk
    )
    return render(request, "portal/service.html", {
        "order": order, "log": order.log.all(), "attachments": order.attachments.filter(visible=True),
        "quotes": order.quotes.exclude(status=Quote.Status.DRAFT).prefetch_related("lines"),
        "shipments": order.shipments.all(),
    })


@customer_required
def quote_list(request):
    return render(request, "portal/quote_list.html", {
        "items": request.user.customer.quotes.exclude(status=Quote.Status.DRAFT).prefetch_related("lines"),
    })


@customer_required
def order_list(request):
    return render(request, "portal/order_list.html", {
        "items": request.user.customer.orders.prefetch_related("lines"),
    })


@customer_required
def order_detail(request, pk):
    order = get_object_or_404(
        request.user.customer.orders.prefetch_related("lines__product", "lines__units", "payments"), pk=pk
    )
    return render(request, "portal/order.html", {"order": order, "shipments": order.shipments.all()})


@customer_required
def profile(request):
    form = ProfileForm(request.POST or None, instance=request.user.customer)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Datos actualizados.")
        return redirect("portal_profile")
    return render(request, "portal/profile.html", {"form": form})
