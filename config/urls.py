from django.conf import settings
from django.conf.urls.static import static
from django.contrib.auth import views as auth
from django.urls import include, path, reverse_lazy

from apps.core.forms import LoginForm, ResetForm
from apps.portal import views as portal
from apps.web import views as web

urlpatterns = [
    path("healthz/", web.healthz),
    path("robots.txt", web.robots),
    path("", web.home, name="home"),
    path("tienda/", web.shop, name="shop"),
    path("tienda/rubro/<slug:slug>/", web.shop, name="shop_category"),
    path("tienda/producto/<slug:slug>/", web.product, name="shop_product"),
    path("carrito/", web.cart, name="cart"),
    path("carrito/actualizar/", web.cart_update, name="cart_update"),
    path("finalizar-compra/", web.checkout, name="checkout"),
    path("pagar/<slug:kind>/<int:pk>/", web.pay, name="pay"),
    path("pagos/mercadopago/vuelta/", web.payment_return, name="payment_return"),
    path("pagos/mercadopago/aviso/", web.payment_webhook, name="payment_webhook"),
    # Enlaces públicos no adivinables
    path("e/<uuid:uid>/", web.equipment_public, name="equipment_public"),
    path("presupuesto/<uuid:token>/", web.quote_public, name="quote_public"),
    path("presupuesto/<uuid:token>/pdf/", web.quote_pdf, name="quote_pdf"),
    path("envio/<uuid:token>/", web.shipment_public, name="shipment_public"),
    # Documentos con control de acceso
    path("soporte/<uuid:uid>/", web.attachment, name="attachment"),
    path("orden/<int:pk>/pdf/", web.service_pdf, name="service_pdf"),
    path("avisos/", web.notifications, name="notifications"),
    path("avisos/leidos/", web.notifications_read, name="notifications_read"),
    # Cuentas
    path("ingresar/", auth.LoginView.as_view(authentication_form=LoginForm, redirect_authenticated_user=True), name="login"),
    path("salir/", auth.LogoutView.as_view(), name="logout"),
    path("registro/", web.register, name="register"),
    path("entrar/", web.after_login, name="after_login"),
    path("clave/", auth.PasswordChangeView.as_view(success_url=reverse_lazy("password_changed")), name="password_change"),
    path("clave/lista/", auth.PasswordChangeDoneView.as_view(), name="password_changed"),
    path("clave/olvidada/", auth.PasswordResetView.as_view(form_class=ResetForm), name="password_reset"),
    path("clave/olvidada/enviada/", auth.PasswordResetDoneView.as_view(), name="password_reset_done"),
    path("clave/nueva/<uidb64>/<token>/", auth.PasswordResetConfirmView.as_view(), name="password_reset_confirm"),
    path("clave/nueva/lista/", auth.PasswordResetCompleteView.as_view(), name="password_reset_complete"),
    # Portal del cliente
    path("mi-cuenta/", portal.home, name="portal_home"),
    path("mi-cuenta/equipos/", portal.equipment_list, name="portal_equipment"),
    path("mi-cuenta/equipos/<int:pk>/", portal.equipment_detail, name="portal_equipment_detail"),
    path("mi-cuenta/service/", portal.service_list, name="portal_service"),
    path("mi-cuenta/service/pedir/", portal.service_request, name="portal_service_request"),
    path("mi-cuenta/service/<int:pk>/", portal.service_detail, name="portal_service_detail"),
    path("mi-cuenta/presupuestos/", portal.quote_list, name="portal_quotes"),
    path("mi-cuenta/pedidos/", portal.order_list, name="portal_orders"),
    path("mi-cuenta/pedidos/<int:pk>/", portal.order_detail, name="portal_order_detail"),
    path("mi-cuenta/datos/", portal.profile, name="portal_profile"),
    path("panel/", include("apps.panel.urls")),
    path("taller/", include("apps.taller.urls")),
]
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
