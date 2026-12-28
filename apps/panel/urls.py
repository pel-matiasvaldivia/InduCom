from django.urls import path, register_converter

from . import views
from .sections import SECTIONS


class ChildConverter:
    regex = "contacto|planta"

    def to_python(self, value):
        return value

    to_url = to_python


register_converter(ChildConverter, "child")
app_name = "panel"

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("buscar/", views.search, name="search"),
    path("api/buscar/<slug:source>/", views.lookup, name="lookup"),
    path("empresa/", views.company, name="company"),
    path("facturacion/", views.billing, name="billing"),
    path("comprobantes/<int:pk>/archivo/", views.invoice_file, name="invoice_file"),
    path("comprobantes/<int:pk>/quitar/", views.invoice_delete, name="invoice_delete"),
    path("mantenimientos/", views.maintenance, name="maintenance"),
    path("clientes/<int:pk>/", views.customer_detail, name="customer_detail"),
    path("clientes/<int:pk>/invitar/", views.customer_invite, name="customer_invite"),
    path("clientes/<int:pk>/<child:kind>/", views.customer_child, name="customer_child"),
    path("clientes/<int:pk>/<child:kind>/<int:child>/", views.customer_child, name="customer_child"),
    path("productos/<int:pk>/", views.product_detail, name="product_detail"),
    path("productos/<int:pk>/stock/", views.product_stock, name="product_stock"),
    path("productos/<int:pk>/unidades/", views.product_units, name="product_units"),
    path("productos/<int:pk>/publicar/", views.product_publish, name="product_publish"),
    path("productos/<int:pk>/fotos/", views.product_images, name="product_images"),
    path("equipos/etiquetas/", views.equipment_labels, name="equipment_labels"),
    path("equipos/<int:pk>/", views.equipment_detail, name="equipment_detail"),
    path("equipos/<int:pk>/accion/", views.equipment_action, name="equipment_action"),
    path("planes/nuevo/", views.plan_form, name="plan_create"),
    path("planes/<int:pk>/editar/", views.plan_form, name="plan_edit"),
    path("ordenes/nueva/", views.service_create, name="service_create"),
    path("ordenes/<int:pk>/", views.service_detail, name="service_detail"),
    path("ordenes/<int:pk>/accion/", views.service_action, name="service_action"),
    path("presupuestos/nuevo/", views.quote_form, name="quote_create"),
    path("presupuestos/<int:pk>/", views.quote_detail, name="quote_detail"),
    path("presupuestos/<int:pk>/editar/", views.quote_form, name="quote_edit"),
    path("presupuestos/<int:pk>/accion/", views.quote_action, name="quote_action"),
    path("pedidos/<int:pk>/", views.order_detail, name="order_detail"),
    path("pedidos/<int:pk>/accion/", views.order_action, name="order_action"),
    path("envios/nuevo/", views.shipment_form, name="shipment_create"),
    path("envios/<int:pk>/", views.shipment_detail, name="shipment_detail"),
    path("envios/<int:pk>/editar/", views.shipment_form, name="shipment_edit"),
    path("consultas/<int:pk>/", views.lead_detail, name="lead_detail"),
    *(url for section in SECTIONS for url in section.urls()),
]
