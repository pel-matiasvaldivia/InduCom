"""Distancias y flete."""

from decimal import Decimal
from unittest import mock

from django.core.cache import cache
from django.test import SimpleTestCase
from django.urls import reverse

from apps.core import geo
from apps.core.models import Company
from apps.customers.models import Customer, Site
from apps.shipping import freight
from apps.shipping.models import Shipment

from .test_flows import Base

WORKSHOP, SAN_RAFAEL = (-32.98, -68.79), (-34.6177, -68.3301)


class PointTests(SimpleTestCase):
    def test_reads_links_and_coordinates(self):
        for text in (
            "-34.6177, -68.3301", "https://www.google.com/maps?q=-34.6177,-68.3301",
            "https://www.google.com/maps/place/Planta/@-30.1,-60.2,17z/data=!3m1!4b1!4m6!3m5!8m2!3d-34.6177!4d-68.3301",
            "https://www.google.com/maps/@-34.6177,-68.3301,15z", "https://www.google.com/maps/search/-34.6177,+-68.3301",
        ):
            self.assertEqual(geo.parse_point(text), SAN_RAFAEL, text)
        # Enlace del teléfono: sólo el identificador (celda S2 verificada con s2sphere)
        self.assertEqual(geo.parse_point("https://www.google.com/maps/place/X/data=!4m2!3m1!1s0x967e0dab990f954f:0x846a107043122b93"), (-32.948898, -68.759692))
        for text in ("", "Ruta 7 km 1000", "https://example.com/", "-95.0, 10.0"):
            self.assertIsNone(geo.parse_point(text), text)

    def test_only_opens_google_short_links(self):
        with mock.patch.object(geo, "_expand", return_value="https://www.google.com/maps/search/-34.6177,+-68.3301") as expand:
            self.assertEqual(geo.parse_point("https://maps.app.goo.gl/abc"), SAN_RAFAEL)
            for url in ("http://maps.app.goo.gl/x", "https://127.0.0.1/x", "https://maps.app.goo.gl.example.com/x"):
                self.assertIsNone(geo.parse_point(url))
            expand.assert_called_once()

    def test_distance(self):
        self.assertAlmostEqual(geo.straight_km(WORKSHOP, SAN_RAFAEL), 187, delta=2)


class FreightTests(Base):
    def setUp(self):
        cache.clear()
        company = Company.get()
        company.latitude, company.longitude = WORKSHOP
        company.freight_base, company.freight_km, company.freight_min = Decimal(5000), Decimal(100), Decimal(20000)
        company.save()
        patcher = mock.patch.object(geo, "locate_city", return_value=SAN_RAFAEL)
        self.locate = patcher.start()
        self.addCleanup(patcher.stop)
        Customer.objects.filter(pk=self.customer.pk).update(city="San Rafael", province="Mendoza", latitude=None, longitude=None)
        Site.objects.all().delete()
        self.customer.refresh_from_db()

    def test_estimate(self):
        quoted = freight.estimate(self.customer)
        self.assertAlmostEqual(quoted.km, 225, delta=3)
        self.assertEqual((quoted.cost, quoted.measured), (Decimal(5000 + 100 * quoted.km), False))
        freight.estimate(Customer.objects.get(pk=self.customer.pk))
        self.locate.assert_called_once()  # queda guardada
        self.customer.road_km = 40
        self.assertEqual((freight.estimate(self.customer).cost, freight.estimate(self.customer).measured), (Decimal(20000), True))
        site = Site.objects.create(customer=self.customer, name="Planta", road_km=300)
        self.assertEqual(freight.estimate(self.customer, site).cost, Decimal(35000))

    def test_without_rate_or_location(self):
        Company.objects.update(freight_km=None)
        self.assertIsNone(freight.estimate(self.customer).cost)
        self.locate.return_value = None
        Customer.objects.update(latitude=None, longitude=None)
        self.assertIsNone(freight.estimate(Customer.objects.get(pk=self.customer.pk)))
        self.client.force_login(self.seller)
        for name, pk in (("customer_detail", self.customer.pk), ("service_detail", self.order.pk), ("quote_detail", self.quote.pk)):
            self.assertEqual(self.client.get(reverse(f"panel:{name}", args=[pk])).status_code, 200)

    def test_customer_form_locates(self):
        self.client.force_login(self.seller)
        url = reverse("panel:customer_edit", args=[self.customer.pk])
        data = {"name": "X", "tax_condition": "ri", "city": "San Rafael", "active": "on", "location": "cualquier cosa"}
        self.assertContains(self.client.post(url, data), "No pudimos leer la ubicación")
        self.client.post(url, {**data, "location": "-33.0, -68.5"})
        self.customer.refresh_from_db()
        self.assertEqual((self.customer.latitude, self.customer.longitude), (-33.0, -68.5))
        self.client.post(url, {**data, "location": ""})
        self.customer.refresh_from_db()
        self.assertIsNone(self.customer.latitude)

    def test_used_in_orders_shipments_and_portal(self):
        cost = freight.estimate(self.customer).cost
        self.client.force_login(self.seller)
        self.assertContains(self.client.get(reverse("panel:customer_detail", args=[self.customer.pk])), "Ver ruta en Google Maps")
        self.act("panel:service_action", self.order.pk, accion="flete")
        self.assertEqual(self.order.lines.get().unit_price, cost)
        before = self.quote.lines.count()
        self.act("panel:quote_action", self.quote.pk, accion="flete")
        self.assertEqual(self.quote.lines.count(), before)  # ya se envió al cliente
        self.act("panel:quote_action", self.quote.pk, accion="reabrir")
        self.act("panel:quote_action", self.quote.pk, accion="flete")
        self.assertEqual(self.quote.lines.last().unit_price, cost)
        self.client.post(reverse("panel:shipment_create"), {
            "direction": "ingreso", "customer": self.customer.pk, "packages": 1,
        })
        self.assertEqual(Shipment.objects.get().cost, cost)
        self.client.force_login(self.client_user)
        self.assertContains(self.client.get(reverse("portal_service_request")), "cada viaje cuesta")

    def test_home_shows_map_only_with_location(self):
        Company.objects.update(google_place="Inducom, Maipú", google_url="https://maps.app.goo.gl/x")
        self.assertContains(self.client.get("/"), "q=Inducom%2C%20Maip%C3%BA&amp;z=15&amp;output=embed")
        self.assertContains(self.client.get("/"), "Ver reseñas en Google")
        Company.objects.update(google_rating=Decimal("4.5"), google_reviews=20)
        self.assertContains(self.client.get("/"), "20 reseñas")
        Company.objects.update(google_place="")
        self.assertNotContains(self.client.get("/"), "output=embed")
