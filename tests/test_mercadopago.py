import hashlib
import hmac
from decimal import Decimal
from unittest import mock

from django.test import override_settings
from django.urls import reverse

from apps.core.models import Notification
from apps.sales import mercadopago, services
from apps.sales.models import Order
from apps.workshop import services as workshop
from apps.workshop.models import ServiceLine, ServiceOrder

from .test_flows import Base

SECRET = "clave-webhook"
LINK = "https://www.mercadopago.com.ar/checkout/v1/redirect?pref_id=1"


@override_settings(MP_ACCESS_TOKEN="TEST-token", MP_WEBHOOK_SECRET=SECRET, SITE_URL="https://inducom.example")
class MercadoPagoTests(Base):
    def setUp(self):
        self.pedido = self.buy((self.blade, Decimal(2)), payment_method="mercadopago")

    def api(self, **payment):
        data = {
            "status": "approved", "currency_id": "ARS", "transaction_amount": str(self.pedido.total),
            "transaction_amount_refunded": 0, "external_reference": f"pedido-{self.pedido.token}", **payment,
        }
        return mock.patch.object(mercadopago, "_call", return_value=data)

    def notify(self, payment_id="555", secret=SECRET, kind="payment", signed_id=None):
        manifest = f"id:{signed_id or payment_id};request-id:req-1;ts:1742505638683;"
        signature = hmac.new(secret.encode(), manifest.encode(), hashlib.sha256).hexdigest()
        return self.client.post(
            f"{reverse('payment_webhook')}?data.id={payment_id}&type={kind}", {}, content_type="application/json",
            headers={"x-request-id": "req-1", "x-signature": f"ts=1742505638683,v1={signature}"},
        ).status_code

    def state(self):
        order = Order.objects.get(pk=self.pedido.pk)
        return order.status, order.balance

    def test_approved_payment_confirms_once(self):
        with self.api():
            self.assertEqual(self.notify(), 200)
            self.assertEqual(self.notify(), 200)
        self.assertEqual(self.pedido.payments.count(), 1)
        self.assertEqual(self.state(), ("confirmado", 0))

    def test_bad_signature_is_rejected_without_calling_the_api(self):
        with self.api() as call:
            self.assertEqual(self.notify(secret="otra"), 401)
            self.assertEqual(self.notify(signed_id="999"), 401)
            self.assertEqual(self.client.post(reverse("payment_webhook")).status_code, 401)
            call.assert_not_called()
        self.assertEqual(self.pedido.payments.count(), 0)

    def test_unsettled_or_foreign_payments_do_nothing(self):
        cases = [{"status": "pending"}, {"status": "in_process"}, {"status": "rejected"}, {"currency_id": "USD"},
                 {"external_reference": "pedido-xxx"}, {"external_reference": None}, {"external_reference": "otro-1"}]
        for case in cases:
            with self.api(**case):
                self.assertEqual(self.notify(), 200, case)
        self.assertEqual(self.state(), ("pendiente", self.pedido.total))

    def test_partial_payment_does_not_confirm(self):
        with self.api(transaction_amount="10.00"):
            self.notify()
        self.assertEqual(self.state(), ("pendiente", self.pedido.total - 10))

    def test_refunds_and_chargebacks(self):
        with self.api():
            self.notify()
        with self.api(transaction_amount_refunded="100"):
            self.notify()
            self.notify()
        self.assertEqual(self.state(), ("confirmado", Decimal(100)))
        with self.api(status="charged_back", status_detail="in_process"):
            self.notify()
        self.assertEqual(self.state()[1], self.pedido.total)
        with self.api(status="charged_back", status_detail="reimbursed"):
            self.notify()
        self.assertEqual(self.state()[1], 0)
        self.assertTrue(Notification.objects.filter(user=self.seller, title__startswith="Devolución").exists())

    def test_payment_on_cancelled_order_is_kept_and_flagged(self):
        services.set_status(self.pedido, "cancelado")
        with self.api():
            self.notify()
        self.assertEqual(self.state(), ("cancelado", 0))
        self.assertTrue(Notification.objects.filter(user=self.seller, title__contains="está cancelado").exists())

    def test_gateway_failure_asks_for_retry(self):
        with mock.patch.object(mercadopago, "_call", side_effect=mercadopago.GatewayError("caído")):
            self.assertEqual(self.notify(), 502)
        with mock.patch.object(mercadopago, "_call", side_effect=mercadopago.GatewayError("no", 404)):
            self.assertEqual(self.notify(), 200)

    def test_checkout_sends_current_balance_and_redirects(self):
        self.client.force_login(self.client_user)
        self.client.post(reverse("cart_update"), {"producto": self.blade.pk, "cantidad": 1})
        with mock.patch.object(mercadopago, "_call", return_value={"init_point": LINK}) as call:
            response = self.client.post(reverse("checkout"), {
                "delivery": "retiro", "contact_phone": "1", "payment_method": "mercadopago",
            })
        self.assertRedirects(response, LINK, fetch_redirect_response=False)
        order = Order.objects.first()
        payload = call.call_args.args[2]
        self.assertEqual(Decimal(str(payload["items"][0]["unit_price"])), order.total)
        self.assertEqual(payload["external_reference"], f"pedido-{order.token}")
        self.assertEqual(payload["back_urls"]["success"], "https://inducom.example/pagos/mercadopago/vuelta/")

    def test_only_the_owner_can_pay(self):
        url = reverse("pay", args=["pedido", self.pedido.pk])
        self.client.force_login(self.other_user)
        self.assertEqual(self.client.post(url).status_code, 404)
        self.client.force_login(self.client_user)
        with mock.patch.object(mercadopago, "_call", side_effect=mercadopago.GatewayError("caído")):
            self.assertContains(self.client.post(url, follow=True), "No pudimos abrir Mercado Pago")

    def test_return_trusts_the_api_and_not_the_url(self):
        self.client.force_login(self.client_user)
        url = reverse("payment_return") + "?payment_id=555&status=approved"
        with self.api(status="rejected"):
            self.assertContains(self.client.get(url, follow=True), "no aprobó el pago")
        self.assertEqual(self.state()[0], "pendiente")
        with self.api():
            self.assertContains(self.client.get(url, follow=True), "Recibimos tu pago")
        self.assertEqual(self.state()[0], "confirmado")

    def test_repair_is_payable_only_when_ready(self):
        workshop.add_line(self.order, ServiceLine(description="Trabajo", quantity=1, unit_price=1000))
        self.assertFalse(self.order.can_pay_online)
        ServiceOrder.objects.filter(pk=self.order.pk).update(work_done="ok")
        workshop.change_status(self.order, "lista")
        self.client.force_login(self.client_user)
        self.assertContains(self.client.get(reverse("portal_service_detail", args=[self.order.pk])), "Mercado Pago")
        with self.api(external_reference=f"orden-{self.order.token}", transaction_amount="1210"):
            self.notify()
        self.assertEqual(ServiceOrder.objects.get(pk=self.order.pk).balance, 0)

    @override_settings(MP_WEBHOOK_SECRET="")
    def test_disabled_without_both_keys(self):
        self.client.force_login(self.client_user)
        page = self.client.get(reverse("portal_order_detail", args=[self.pedido.pk]))
        self.assertNotContains(page, "con Mercado Pago</button>")
        self.assertEqual(self.client.post(reverse("payment_webhook")).status_code, 404)
        self.client.post(reverse("cart_update"), {"producto": self.blade.pk, "cantidad": 1})
        self.assertNotContains(self.client.get(reverse("checkout")), "mercadopago")
