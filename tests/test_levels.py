"""Niveles de usuario: administrativo contable y técnico con su aplicación."""

import io
import uuid
from decimal import Decimal

from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from apps.core.models import Notification, User
from apps.customers.models import Customer
from apps.equipment.models import Equipment, MaintenancePlan
from apps.sales.models import Invoice, Order
from apps.workshop import services as workshop
from apps.workshop.models import ServiceLine, ServiceOrder

from .test_flows import Base, png


class DemoTests(TestCase):
    def test_full_demo(self):
        out = io.StringIO()
        call_command("seed_demo", stdout=out)
        password = out.getvalue().split("Contraseña: ")[1].strip()
        self.assertTrue(self.client.login(username="ventas@demo.example", password=password))
        self.assertEqual(self.client.get(reverse("panel:billing")).status_code, 200)
        self.assertTrue(ServiceOrder.objects.filter(status="entregada").exists())


class AccountingTests(Base):
    def setUp(self):
        self.sale = self.buy((self.blade, Decimal(2)))
        self.client.force_login(self.accountant)

    def invoice(self, number="0001-00000001", kind="fa", amount=None, **extra):
        return self.act("panel:order_action", self.sale.pk, accion="comprobante", **{
            "comprobante-kind": kind, "comprobante-number": number, "comprobante-issued_on": "2026-01-10",
            "comprobante-amount": amount or self.sale.total,
        }, **extra)

    def test_billing_tracks_what_is_missing(self):
        page = self.client.get(reverse("panel:billing"))
        self.assertContains(page, self.sale.number)
        self.assertNotContains(page, self.order.number)  # todavía no está lista
        self.invoice(**{"comprobante-file": png()})
        self.act("panel:order_action", self.sale.pk, accion="pago", amount=self.sale.total, method="efectivo", paid_on="2026-01-10")
        sale = Order.objects.get(pk=self.sale.pk)
        self.assertEqual((sale.uninvoiced, sale.balance, sale.status), (0, 0, "confirmado"))
        self.assertNotContains(self.client.get(reverse("panel:billing")), self.sale.number)
        self.assertContains(self.client.get(reverse("panel:billing") + "?ver=todos&q=0001-0000"), self.sale.number)
        url = reverse("panel:invoice_file", args=[Invoice.objects.get().pk])
        self.assertEqual(self.client.get(url).status_code, 200)
        self.client.force_login(self.client_user)
        self.assertEqual(self.client.get(url).status_code, 403)

    def test_invoice_limits(self):
        self.assertContains(self.invoice(amount=self.sale.total + 1), "supera lo pendiente de facturar")
        self.assertContains(self.invoice(kind="nca", amount=1), "supera lo facturado")
        self.invoice()
        self.assertContains(self.invoice("0001-00000002", amount=1), "supera lo pendiente")
        self.assertContains(self.invoice(kind="nca", amount=100), "Comprobante registrado")
        self.assertEqual(Order.objects.get(pk=self.sale.pk).uninvoiced, 100)
        self.assertContains(self.invoice(amount=100), "Ya hay un comprobante")

    def test_spreadsheet_is_safe(self):
        Customer.objects.filter(pk=self.customer.pk).update(name="=1+1")
        response = self.client.get(reverse("panel:billing") + "?formato=csv")
        self.assertIn("'=1+1", response.content.decode())

    def test_service_orders_are_read_only(self):
        url = reverse("panel:service_detail", args=[self.order.pk])
        page = self.client.get(url)
        self.assertContains(page, self.order.diagnosis)
        self.assertNotContains(page, "Avanzar la orden")
        self.assertNotContains(page, "Agregar repuesto")
        self.assertEqual(self.client.post(url, {"diagnosis": "x"}).status_code, 403)
        for action in ("estado", "renglon", "tareas", "adjuntar", "quitar_adjunto"):
            response = self.client.post(reverse("panel:service_action", args=[self.order.pk]), {"accion": action})
            self.assertEqual(response.status_code, 403, action)
        for action in ("estado", "cargo"):
            response = self.client.post(reverse("panel:order_action", args=[self.sale.pk]), {"accion": action, "status": "cancelado"})
            self.assertEqual(response.status_code, 403, action)
        self.assertEqual(Order.objects.get(pk=self.sale.pk).status, "pendiente")

    def test_last_superadmin_cannot_be_demoted(self):
        self.client.force_login(self.admin)
        url = reverse("panel:user_edit", args=[self.admin.pk])
        data = {"email": self.admin.email, "role": "ventas", "is_active": "on"}
        self.assertContains(self.client.post(url, data), "único superadmin")
        User.objects.create_superuser("otra@demo.example", "x")
        self.client.post(url, data)
        self.admin.refresh_from_db()
        self.assertEqual(self.admin.role, "ventas")


class TechnicianTests(Base):
    def setUp(self):
        self.client.force_login(self.tech)

    def send(self, url, key=None, **data):
        return self.client.post(url, {"clave": key or uuid.uuid4(), **data}, headers={"X-Taller": "1"})

    def intake(self, key=None, **data):
        return self.send(reverse("taller:intake"), key, **{
            "registered": "no", "name": "Sierra nueva", "equipment_kind": "herramienta", "serial_number": "ABC-1",
            "customer": self.customer.pk, "kind": "reparacion", "priority": "normal", "reported_issue": "No arranca", **data,
        })

    def work(self, order, key=None, **data):
        order.refresh_from_db()
        return self.send(reverse("taller:order", args=[order.pk]), key, **{
            "diagnosis": order.diagnosis, "antes_diagnosis": order.diagnosis,
            "work_done": order.work_done, "antes_work_done": order.work_done, **data,
        })

    def test_intake_of_new_equipment_happens_once(self):
        key, plan = uuid.uuid4(), MaintenancePlan.objects.get()
        first = self.intake(key, photos=[png(), png()], plan=plan.pk)
        again = self.intake(key, photos=[png(), png()], plan=plan.pk)  # el teléfono reenvía
        self.assertEqual((first.status_code, again.status_code), (200, 200))
        self.assertEqual(first.json()["url"], again.json()["url"])
        unit = Equipment.objects.get(serial_number="ABC-1")
        order = unit.service_orders.get()
        self.assertEqual((order.status, order.technician, order.attachments.count()), ("ingresada", self.tech, 2))
        self.assertEqual((unit.status, unit.schedules.count()), ("en_taller", 3))

    def test_intake_rules(self):
        self.assertIn("uno solo", str(self.intake(customer="").json()))
        self.assertIn("uno solo", str(self.intake(own="on").json()))
        self.intake()
        self.assertIn("Ya hay un equipo con esa serie", str(self.intake().json()))
        busy = self.send(reverse("taller:intake"), registered="si", equipment=self.order.equipment_id,
                         kind="reparacion", priority="normal", reported_issue="x")
        self.assertEqual(busy.status_code, 422)
        self.assertIn(self.order.number, str(busy.json()))

    def test_unknown_customer_is_created_and_reported(self):
        self.intake(customer="", new_customer="Carnicería Sur", new_customer_phone="123")
        customer = Customer.objects.get(name="Carnicería Sur")
        self.assertEqual(Equipment.objects.get(serial_number="ABC-1").customer, customer)
        self.assertTrue(Notification.objects.filter(user=self.seller, title__contains="Carnicería Sur").exists())

    def test_intake_continues_the_order_requested_by_the_customer(self):
        asked = ServiceOrder.objects.get(status="solicitada")
        self.send(reverse("taller:intake"), registered="si", equipment=asked.equipment_id, kind="reparacion",
                  priority="alta", reported_issue="Llegó sin cable")
        asked.refresh_from_db()
        self.assertEqual((asked.status, asked.technician, asked.priority), ("ingresada", self.tech, "alta"))
        self.assertIn("Vibra al arrancar", asked.reported_issue)
        self.assertIn("Llegó sin cable", asked.reported_issue)
        self.assertEqual(asked.equipment.service_orders.count(), 1)

    def test_maintenance_from_start_to_end(self):
        self.intake(plan=MaintenancePlan.objects.get().pk, kind="preventivo")
        order = Equipment.objects.get(serial_number="ABC-1").service_orders.get()
        tasks = list(order.tasks.values_list("pk", flat=True))
        self.assertIn("Trabajo realizado", str(self.work(order, status="entregada").json()))
        response = self.work(order, con_tareas="1", tarea=tasks[0], work_done="Lubricada", status="entregada", photos=png(), stage="final")
        self.assertEqual(response.status_code, 200)
        order.refresh_from_db()
        self.assertEqual((order.status, order.attachments.get().stage), ("entregada", "final"))
        self.assertEqual(order.equipment.schedules.exclude(last_done=None).count(), 1)

    def test_late_text_does_not_overwrite_someone_else(self):
        ServiceOrder.objects.filter(pk=self.order.pk).update(diagnosis="Escrito en el panel")
        url = reverse("taller:order", args=[self.order.pk])
        response = self.send(url, diagnosis="Desde el teléfono", antes_diagnosis="Texto viejo")
        self.assertEqual(response.status_code, 422)
        self.assertEqual(self.send(url, diagnosis="Texto viejo", antes_diagnosis="Texto viejo", work_done="Listo").status_code, 200)
        self.order.refresh_from_db()
        self.assertEqual((self.order.diagnosis, self.order.work_done), ("Escrito en el panel", "Listo"))

    def test_office_decisions_are_not_available(self):
        for status in ("aprobada", "en_reparacion", "cancelada"):  # espera la respuesta del cliente
            self.assertEqual(self.work(self.order, status=status).status_code, 422, status)
        workshop.answer_quote(self.quote, True, "Ana")
        self.order.refresh_from_db()
        self.assertEqual(self.work(self.order, status="cancelada").status_code, 422)
        self.assertEqual(self.work(self.order, status="en_reparacion").status_code, 200)
        notice = Notification.objects.get(user=self.tech, title__contains="aprobó")
        self.assertRedirects(self.client.get(notice.url), reverse("taller:order", args=[self.order.pk]))

    def test_parts_leave_stock_without_showing_prices(self):
        before = self.blade.current_available()
        url = reverse("taller:order_part", args=[self.order.pk])
        key = uuid.uuid4()
        self.assertEqual(self.send(url, key, product=self.blade.pk, quantity=2).status_code, 200)
        self.assertEqual(self.send(url, key, product=self.blade.pk, quantity=2).status_code, 200)
        self.blade.refresh_from_db()
        self.assertEqual(self.blade.current_available(), before - 2)
        self.assertEqual(ServiceLine.objects.get(order=self.order).unit_price, self.blade.price)
        self.assertEqual(self.send(url, product=self.blade.pk, quantity=999).status_code, 422)
        pages = [reverse("taller:order", args=[self.order.pk]), reverse("taller:data"), reverse("taller:home"),
                 reverse("taller:equipment", args=[self.order.equipment_id]),
                 reverse("taller:lookup", args=["repuestos"]) + "?q=hoja"]
        for page in pages:
            html = self.client.get(page).content.decode()
            self.assertNotIn("$", html, page)
            self.assertNotIn(str(self.blade.price), html, page)
        self.assertEqual(self.client.get(reverse("service_pdf", args=[self.order.pk])).status_code, 404)

    def test_submission_key_belongs_to_its_user(self):
        key = uuid.uuid4()
        self.intake(key)
        self.client.force_login(self.seller)
        self.assertEqual(self.intake(key, serial_number="OTRA").status_code, 422)

    def test_qr_opens_the_app(self):
        unit = self.order.equipment
        target = reverse("taller:equipment", args=[unit.pk])
        for url in (unit.get_absolute_url(), reverse("taller:scanned", args=[unit.uid]), reverse("panel:equipment_detail", args=[unit.pk])):
            self.assertRedirects(self.client.get(url), target)

    def test_installable(self):
        manifest = self.client.get(reverse("taller:manifest")).json()
        self.assertEqual((manifest["display"], manifest["start_url"]), ("standalone", "/taller/"))
        worker = self.client.get(reverse("taller:sw"))
        self.assertIn("javascript", worker["Content-Type"])
        self.assertIn("no-store", worker["Cache-Control"])
        self.assertNotIn("&quot;", worker.content.decode())
