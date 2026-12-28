from django.urls import path

from . import views

app_name = "taller"
urlpatterns = [
    path("", views.home, name="home"),
    path("ingreso/", views.intake, name="intake"),
    path("mantenimientos/", views.maintenance, name="maintenance"),
    path("ordenes/", views.orders, name="orders"),
    path("ordenes/<int:pk>/", views.order, name="order"),
    path("ordenes/<int:pk>/repuesto/", views.order_part, name="order_part"),
    path("equipos/<int:pk>/", views.equipment, name="equipment"),
    path("equipos/<int:pk>/etiqueta/", views.label, name="label"),
    path("e/<uuid:uid>/", views.scanned, name="scanned"),
    path("buscar/<slug:source>/", views.lookup, name="lookup"),
    path("datos/", views.offline_data, name="data"),
    path("sin-conexion/", views.offline, name="offline"),
    path("manifest.webmanifest", views.manifest, name="manifest"),
    path("sw.js", views.service_worker, name="sw"),
]
