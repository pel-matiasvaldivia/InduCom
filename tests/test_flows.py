import io
import shutil
import tempfile
from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from apps.catalog.models import Product
from apps.catalog.services import move_stock
from apps.core.models import Lead, OutboundEmail, User
from apps.core.services import BusinessError, queue_email, send_pending_emails
from apps.customers.models import Customer
from apps.equipment.models import Equipment, MaintenancePlan
from apps.equipment.services import notify_due_maintenance, sync_schedules
from apps.sales import services as sales
from apps.sales.models import Order, Payment
from apps.shipping import services as shipping
from apps.shipping.models import Shipment
from apps.workshop import services as workshop
from apps.workshop.models import Attachment, Quote, QuoteLine, ServiceLine, ServiceOrder

PASSWORD = "Clave-de-prueba-9"
TMP = tempfile.mkdtemp()


def png():
    buffer = io.BytesIO()
    Image.new("RGB", (40, 30), "red").save(buffer, "PNG")
    return SimpleUploadedFile("foto.png", buffer.getvalue(), "image/png")


@override_settings(
    DEBUG=False,
    MEDIA_ROOT=TMP,
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}},
    STORAGES={
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "private": {"BACKEND": "django.core.files.storage.FileSystemStorage", "OPTIONS": {"location": TMP + "/priv"}},
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    },
)
class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_demo", password=PASSWORD, basica=True, stdout=io.StringIO())
        cls.admin = User.objects.create_superuser("admin@demo.example", PASSWORD)
        cls.seller = User.objects.get(email="ventas@demo.example")
        cls.tech = User.objects.get(email="tecnico@demo.example")
        cls.accountant = User.objects.get(email="contable@demo.example")
        cls.client_user = User.objects.get(email="cliente@demo.example")
        cls.customer = cls.client_user.customer
        cls.other = Customer.objects.create(name="Otro frigorífico", email="otro@demo.example")
        cls.other_user = User.objects.create_user("otro@demo.example", PASSWORD, customer=cls.other)
        cls.saw = Product.objects.get(sku="DEMO-SC-01")  # 2 unidades serializadas
        cls.blade = Product.objects.get(sku="DEMO-R-101")  # 24 en stock
        cls.order = ServiceOrder.objects.get(status="espera_aprobacion")
        cls.quote = Quote.objects.get()

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(TMP, ignore_errors=True)

    def buy(self, *items, **extra):
        return sales.place_cart_order(Order(customer=self.customer, **extra), items, self.client_user)

    def act(self, name, pk, **data):
        return self.client.post(reverse(name, args=[pk]), data, follow=True)


class StockTests(Base):
    def test_never_negative(self):
        with self.assertRaises(BusinessError):
            move_stock(self.blade, Decimal(-25), "ajuste")
        self.blade.refresh_from_db()
        self.assertEqual(self.blade.stock, 24)

    def test_service_line_uses_and_returns_parts(self):
        line = workshop.add_line(
            self.order, ServiceLine(product=self.blade, description="Hoja", quantity=Decimal(3), unit_price=100)
        )
        self.blade.refresh_from_db()
        self.assertEqual(self.blade.stock, 21)
        workshop.remove_line(line)
        self.blade.refresh_from_db()
        self.assertEqual(self.blade.stock, 24)
        self.assertEqual(self.blade.movements.first().balance, 24)


class SalesTests(Base):
    def test_unit_is_reserved_then_transferred_with_warranty_and_plan(self):
        order = self.buy((self.saw, Decimal(1)), (self.blade, Decimal(2)))
        self.assertEqual(order.total, self.saw.final_price + self.blade.final_price * 2)
        self.assertEqual(self.saw.current_available(), 1)
        unit = Equipment.objects.get(order_line__order=order)
        self.assertEqual((unit.status, unit.customer), ("reservado", None))

        sales.register_payment(order, Payment(amount=order.total, method="transferencia"), self.seller)
        order.refresh_from_db()
        self.assertEqual(order.status, "confirmado")
        shipment = shipping.create_shipment(Shipment(customer=self.customer, order=order), self.seller)
        shipping.add_event(shipment, "despachado", user=self.seller)
        order.refresh_from_db()
        self.assertEqual(order.status, "despachado")
        shipping.add_event(shipment, "entregado", user=self.seller)
        order.refresh_from_db()
        unit.refresh_from_db()
        self.assertEqual(order.status, "entregado")
        self.assertEqual((unit.status, unit.customer), ("operativo", self.customer))
        self.assertTrue(unit.in_warranty)
        self.assertEqual(unit.schedules.count(), 3)
        self.assertTrue(unit.events.filter(kind="envio").exists())

    def test_cannot_oversell_and_failure_leaves_no_trace(self):
        before = Order.objects.count()
        with self.assertRaises(BusinessError):
            self.buy((self.blade, Decimal(1)), (self.saw, Decimal(3)))
        self.assertEqual(Order.objects.count(), before)
        self.blade.refresh_from_db()
        self.assertEqual(self.blade.stock, 24)
        self.assertEqual(self.saw.current_available(), 2)

    def test_cancel_releases_everything(self):
        order = self.buy((self.saw, Decimal(2)), (self.blade, Decimal(4)))
        sales.set_status(order, "cancelado")
        self.blade.refresh_from_db()
        self.assertEqual(self.blade.stock, 24)
        self.assertEqual(self.saw.current_available(), 2)

    def test_overpayment_rejected(self):
        order = self.buy((self.blade, Decimal(1)))
        with self.assertRaises(BusinessError):
            sales.register_payment(order, Payment(amount=order.total + 1), self.seller)

    def test_shop_checkout_by_http(self):
        self.client.force_login(self.client_user)
        self.client.post(reverse("cart_update"), {"producto": self.blade.pk, "cantidad": 2})
        self.assertContains(self.client.get(reverse("cart")), self.blade.name)
        response = self.client.post(reverse("checkout"), {
            "delivery": "envio", "shipping_address": "Calle 1", "contact_phone": "123", "payment_method": "transferencia",
        }, follow=True)
        order = Order.objects.get()
        self.assertContains(response, order.number)
        self.assertEqual(self.client.session["cart"], {})

    def test_shop_checkout_of_a_machine_reserves_its_unit(self):
        self.client.force_login(self.client_user)
        self.client.post(reverse("cart_update"), {"producto": self.saw.pk, "cantidad": 1})
        self.client.post(reverse("checkout"), {
            "delivery": "retiro", "contact_phone": "123", "payment_method": "transferencia",
        })
        self.assertEqual(Equipment.objects.get(order_line__order=Order.objects.get()).status, "reservado")


class WorkshopTests(Base):
    def test_full_repair_through_quote(self):
        self.assertEqual(self.quote.status, "enviado")
        url = self.quote.get_absolute_url()
        self.client.post(url, {"name": "Ana", "respuesta": "aprobar"})
        self.quote.refresh_from_db()
        self.order.refresh_from_db()
        self.assertEqual((self.quote.status, self.quote.answered_by), ("aprobado", "Ana"))
        self.assertEqual(self.order.status, "aprobada")
        # Una segunda respuesta no cambia nada
        self.client.post(url, {"name": "Ana", "respuesta": "rechazar"})
        self.quote.refresh_from_db()
        self.assertEqual(self.quote.status, "aprobado")

        workshop.import_quote_lines(self.quote, self.seller)
        self.assertEqual(self.order.total, self.quote.total)
        self.assertEqual(Product.objects.get(sku="DEMO-R-103").stock, 1)
        with self.assertRaises(BusinessError):
            workshop.import_quote_lines(self.quote, self.seller)

        with self.assertRaises(BusinessError):
            workshop.change_status(self.order, "lista")
        ServiceOrder.objects.filter(pk=self.order.pk).update(work_done="Cambio de sellos")
        workshop.change_status(self.order, "lista")
        done = workshop.change_status(self.order, "entregada")
        self.assertIsNotNone(done.warranty_until)
        self.assertEqual(Equipment.objects.get(pk=done.equipment_id).status, "operativo")
        with self.assertRaises(BusinessError):
            workshop.add_line(done, ServiceLine(description="x", quantity=1))

    def test_preventive_order_renews_only_done_tasks(self):
        unit = Equipment.objects.get(serial_number="DEMO-C-1")
        workshop.change_status(self.order, "cancelada")
        order = workshop.create_order(ServiceOrder(equipment=unit, kind="preventivo", reported_issue="Plan", work_done="ok"))
        self.assertEqual(order.tasks.count(), 2)  # mensual vencida y trimestral próxima
        first, second = order.tasks.all()
        second_due = second.schedule.next_due
        order.tasks.filter(pk=first.pk).update(done=True)
        workshop.change_status(order, "entregada")
        first.schedule.refresh_from_db()
        second.schedule.refresh_from_db()
        self.assertEqual(first.schedule.last_done, timezone.localdate())
        self.assertEqual(second.schedule.next_due, second_due)

    def test_expired_quote_cannot_be_approved(self):
        Quote.objects.update(valid_until=timezone.localdate() - timedelta(days=1))
        self.client.post(self.quote.get_absolute_url(), {"name": "Ana", "respuesta": "aprobar"})
        self.quote.refresh_from_db()
        self.assertEqual(self.quote.status, "enviado")
        workshop.expire_quotes()
        self.quote.refresh_from_db()
        self.assertEqual(self.quote.status, "vencido")

    def test_sale_quote_becomes_order(self):
        quote = Quote.objects.create(customer=self.customer, title="Venta", valid_until=timezone.localdate())
        QuoteLine.objects.create(quote=quote, product=self.saw, description="Sierra", quantity=1, unit_price=1000)
        workshop.send_quote(quote)
        workshop.answer_quote(quote, True, "Ana")
        order = sales.order_from_quote(quote, self.seller)
        self.assertEqual(order.total, Decimal("1210.00"))
        self.assertEqual(self.saw.current_available(), 1)
        with self.assertRaises(BusinessError):
            sales.order_from_quote(quote, self.seller)


class NotificationTests(Base):
    def test_maintenance_notice_is_sent_once_and_again_when_overdue(self):
        OutboundEmail.objects.all().delete()
        self.assertEqual(notify_due_maintenance(), 2)  # un grupo vencido y uno próximo
        first = OutboundEmail.objects.count()
        self.assertEqual(first, 4)  # cliente y contacto de mantenimiento, por cada grupo
        self.assertEqual(notify_due_maintenance(), 0)
        self.assertEqual(notify_due_maintenance(timezone.localdate() + timedelta(days=6)), 1)  # la próxima pasó a vencida
        self.assertGreater(self.client_user.notifications.count(), 0)

    def test_opted_out_customer_gets_no_email(self):
        self.customer.contacts.all().delete()
        Customer.objects.filter(pk=self.customer.pk).update(receives_notifications=False)
        OutboundEmail.objects.all().delete()
        notify_due_maintenance()
        self.assertEqual(OutboundEmail.objects.count(), 0)

    def test_failed_mail_is_retried(self):
        OutboundEmail.objects.all().delete()
        queue_email("a@demo.example", "Hola", "Cuerpo", "/x/")
        with mock.patch("apps.core.services.EmailMultiAlternatives.send", side_effect=OSError("sin red")):
            self.assertEqual(send_pending_emails(), 0)
        item = OutboundEmail.objects.get()
        self.assertEqual((item.status, item.attempts), ("pendiente", 1))
        OutboundEmail.objects.update(next_attempt_at=timezone.now())
        self.assertEqual(send_pending_emails(), 1)
        self.assertIn("http://localhost:8080/x/", mail.outbox[0].body)


class AccessTests(Base):
    def test_customers_are_isolated(self):
        attachment = Attachment.objects.create(order=self.order, file=png(), visible=True)
        hidden = Attachment.objects.create(order=self.order, file=png(), visible=False)
        order = self.buy((self.blade, Decimal(1)))
        private = [
            reverse("portal_equipment_detail", args=[self.order.equipment_id]),
            reverse("portal_service_detail", args=[self.order.pk]), reverse("service_pdf", args=[self.order.pk]),
            reverse("portal_order_detail", args=[order.pk]), attachment.get_absolute_url(),
        ]
        for url in private:
            self.client.logout()
            self.assertEqual(self.client.get(url).status_code, 302, url)
            self.client.force_login(self.other_user)
            self.assertEqual(self.client.get(url).status_code, 404, url)
            self.client.force_login(self.client_user)
            self.assertEqual(self.client.get(url).status_code, 200, url)
        self.assertEqual(self.client.get(hidden.get_absolute_url()).status_code, 404)

    def test_customer_cannot_request_service_for_foreign_equipment(self):
        self.client.force_login(self.other_user)
        before = ServiceOrder.objects.count()
        self.client.post(reverse("portal_service_request"), {
            "equipment": self.order.equipment_id, "kind": "reparacion", "priority": "normal", "reported_issue": "x",
        })
        self.assertEqual(ServiceOrder.objects.count(), before)

    def test_roles(self):
        books = self.accountant
        cases = [(self.client_user, "panel:dashboard", 403), (self.tech, "panel:customer_list", 403),
                 (self.tech, "panel:service_list", 403), (self.tech, "panel:product_list", 403),
                 (self.tech, "panel:billing", 403), (self.tech, "taller:home", 200), (self.tech, "panel:dashboard", 302),
                 (self.client_user, "taller:home", 403), (books, "taller:home", 403), (books, "panel:billing", 200),
                 (books, "panel:service_list", 200), (books, "panel:order_list", 200), (books, "panel:payment_list", 200),
                 (books, "panel:quote_list", 403), (books, "panel:customer_list", 403), (books, "panel:equipment_list", 403),
                 (books, "panel:product_list", 403), (books, "panel:user_list", 403), (books, "panel:service_create", 403),
                 (self.seller, "panel:user_list", 403),
                 (self.seller, "panel:quote_list", 200), (self.admin, "panel:user_list", 200)]
        for user, name, code in cases:
            self.client.force_login(user)
            self.assertEqual(self.client.get(reverse(name)).status_code, code, name)

    def test_public_qr_hides_owner(self):
        response = self.client.get(self.order.equipment.get_absolute_url())
        self.assertContains(response, self.order.equipment.code)
        self.assertNotContains(response, self.customer.name)
        self.assertNotContains(response, self.order.number)

    def test_draft_quote_is_not_public(self):
        Quote.objects.update(status="borrador")
        self.assertEqual(self.client.get(self.quote.get_absolute_url()).status_code, 404)
        self.assertEqual(self.client.get(reverse("quote_pdf", args=[self.quote.token])).status_code, 404)

    def test_registration_never_joins_existing_customer(self):
        self.client.post(reverse("register"), {
            "name": "Intruso", "company": "X", "cuit": self.customer.cuit, "tax_condition": "ri",
            "email": self.customer.email, "phone": "1", "password": PASSWORD,
        })
        user = User.objects.get(email=self.customer.email)
        self.assertNotEqual(user.customer_id, self.customer.pk)
        self.assertEqual(user.role, "cliente")

    def test_login_is_throttled(self):
        for _ in range(8):
            self.client.post(reverse("login"), {"username": self.seller.email, "password": "mal"})
        response = self.client.post(reverse("login"), {"username": self.seller.email, "password": PASSWORD})
        self.assertContains(response, "Demasiados intentos")

    def test_upload_type_is_checked(self):
        self.client.force_login(self.seller)
        bad = SimpleUploadedFile("x.html", b"<script>", "text/html")
        self.act("panel:service_action", self.order.pk, accion="adjuntar", files=bad, stage="proceso")
        self.assertEqual(self.order.attachments.count(), 0)
        self.act("panel:service_action", self.order.pk, accion="adjuntar", files=[png(), png()], stage="proceso", visible="on")
        self.assertEqual(self.order.attachments.count(), 2)


class PanelTests(Base):
    def test_every_screen_renders(self):
        """Recorre todos los enlaces internos del sitio, el portal y el panel."""
        Attachment.objects.create(order=self.order, file=png())
        order = self.buy((self.saw, Decimal(1)))
        shipping.create_shipment(Shipment(customer=self.customer, order=order), self.seller)
        Lead.objects.create(name="Ana", email="a@demo.example", message="Hola")
        import re

        for user in (None, self.client_user, self.tech, self.accountant, self.seller, self.admin):
            self.client.logout()
            if user:
                self.client.force_login(user)
            start = "/panel/" if user and user.is_team else "/mi-cuenta/" if user else "/"
            queue, seen = [start, "/", "/avisos/", "/robots.txt", "/clave/olvidada/", "/registro/"], set()
            while queue:
                url = queue.pop()
                key = re.sub(r"[?#].*", "", url)
                if key in seen or key.startswith(("/static/", "/media/", "//")):
                    continue
                seen.add(key)
                response = self.client.get(url.split("#")[0])
                self.assertIn(response.status_code, (200, 302), f"{user}: {url}")
                if response.status_code == 200 and "text/html" in response["Content-Type"]:
                    html = response.content.decode()
                    self.assertNotIn("{%", html, url)
                    queue += [u.replace("&amp;", "&") for u in re.findall(r'(?:href|src)="(/[^"]*)"', html)]
                elif response.status_code == 302:
                    queue.append(response.url if response.url.startswith("/") else "/")
            self.assertGreater(len(seen), 15)

    def test_create_quote_from_panel(self):
        self.client.force_login(self.seller)
        response = self.client.post(reverse("panel:quote_create"), {
            "customer": self.customer.pk, "title": "Hojas", "valid_until": timezone.localdate().isoformat(),
            "lines-TOTAL_FORMS": 2, "lines-INITIAL_FORMS": 0, "lines-MIN_NUM_FORMS": 1, "lines-MAX_NUM_FORMS": 1000,
            "lines-0-product": self.blade.pk, "lines-0-description": "Hoja", "lines-0-quantity": "2",
            "lines-0-unit_price": "100.50", "lines-0-vat_rate": "21.00",
            "lines-1-description": "", "lines-1-DELETE": "on", "lines-1-quantity": "1", "lines-1-vat_rate": "21.00",
        }, follow=True)
        quote = Quote.objects.first()
        self.assertContains(response, quote.number)
        self.assertEqual((quote.lines.count(), quote.total), (1, Decimal("243.21")))

    def test_register_units_and_duplicate_serial(self):
        self.client.force_login(self.seller)
        self.act("panel:product_units", self.saw.pk, serials="A-1\nA-2\n-")
        self.assertEqual(self.saw.current_available(), 5)
        self.act("panel:product_units", self.saw.pk, serials="A-3\nA-1")
        self.assertEqual(self.saw.current_available(), 5)

    def test_equipment_and_order_from_panel(self):
        self.client.force_login(self.seller)
        self.client.post(reverse("panel:equipment_create"), {
            "name": "Sierra usada", "kind": "herramienta", "condition": "nuevo", "customer": self.customer.pk,
            "serial_number": "Z9", "maintenance_plan": MaintenancePlan.objects.get().pk,
        })
        unit = Equipment.objects.get(serial_number="Z9")
        self.assertEqual((unit.status, unit.schedules.count()), ("operativo", 3))
        self.client.post(reverse("panel:service_create"), {
            "equipment": unit.pk, "kind": "reparacion", "priority": "normal", "reported_issue": "No corta",
        })
        unit.refresh_from_db()
        order = unit.service_orders.get()
        self.assertEqual((unit.status, order.customer), ("en_taller", self.customer))
        self.client.post(reverse("panel:service_detail", args=[order.pk]), {"work_done": "Listo", "priority": "normal"})
        self.act("panel:service_action", order.pk, accion="renglon", **{
            "line-product": self.blade.pk, "line-kind": "repuesto", "line-description": "Hoja", "line-quantity": "1",
            "line-unit_price": "10", "line-vat_rate": "21.00",
        })
        self.assertEqual(order.lines.count(), 1)
        self.act("panel:service_action", order.pk, accion="estado", status="lista", note="")
        order.refresh_from_db()
        self.assertEqual((order.status, order.work_done), ("lista", "Listo"))

    def test_changing_plan_interval_moves_due_dates(self):
        plan = MaintenancePlan.objects.get()
        unit = Equipment.objects.get(serial_number="DEMO-C-3")
        task = plan.tasks.first()
        task.interval_days = 10
        task.save()
        unit.maintenance_plan = plan
        sync_schedules(unit)
        schedule = unit.schedules.get(task=task)
        self.assertEqual(schedule.next_due, schedule.start + timedelta(days=10))

    def test_contact_form_and_honeypot(self):
        data = {"name": "Ana", "email": "a@demo.example", "topic": "compra", "message": "Hola"}
        self.client.post("/", {**data, "website": "spam"})
        self.assertEqual(Lead.objects.count(), 0)
        self.client.post("/", data)
        self.assertEqual(Lead.objects.count(), 1)
