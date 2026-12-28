"""Publicación en la tienda y productos de ejemplo."""

from decimal import Decimal

from django.core.management import call_command
from django.urls import reverse

from apps.catalog.models import Category, Product
from apps.equipment.models import Equipment

from .test_flows import Base


class PublishTests(Base):
    def test_checklist_and_publish(self):
        product = Product.objects.create(
            sku="NUEVO-1", name="Picadora", category=Category.objects.create(name="Otra"), serialized=True,
        )
        page, shop = reverse("panel:product_detail", args=[product.pk]), reverse("shop")
        self.client.force_login(self.seller)
        for text in ("Falta una foto", "Falta el precio", "número de serie: hasta"):
            self.assertContains(self.client.get(page), text)
        self.assertNotContains(self.client.get(shop), "Picadora")
        self.act("panel:product_publish", product.pk)
        self.assertContains(self.client.get(shop), "Picadora")
        self.client.force_login(self.client_user)
        self.assertEqual(self.client.post(reverse("panel:product_publish", args=[product.pk])).status_code, 403)

    def test_empty_shop_message(self):
        Product.objects.update(published=False)
        self.assertContains(self.client.get(reverse("shop")), "Estamos cargando el catálogo")
        self.client.force_login(self.seller)
        self.assertContains(self.client.get(reverse("shop")), "Cargar el primero")


class ExampleTests(Base):
    def test_load_twice_and_remove(self):
        before = set(Product.objects.values_list("sku", flat=True)), Equipment.objects.count()
        call_command("ejemplos_tienda", stdout=open("/dev/null", "w"))
        call_command("ejemplos_tienda", stdout=open("/dev/null", "w"))
        examples = Product.objects.published().with_available().filter(sku__startswith="EJEMPLO-")
        self.assertEqual({p.sku[8:]: p.available for p in examples}, {
            "CORTADORA": 2, "SIERRA": 1, "PICADORA": 3, "VITRINA": 1,
        })
        self.assertTrue(all(p.cover.size for p in examples))
        self.assertContains(self.client.get(reverse("shop")), "Consultar precio")
        cutter = examples.get(sku="EJEMPLO-CORTADORA")
        self.assertEqual(self.client.post(reverse("cart_update"), {"producto": cutter.pk, "cantidad": 1}).status_code, 302)
        self.assertContains(self.client.get(reverse("cart")), cutter.name)
        self.quote.lines.create(description="x", unit_price=Decimal(1), product=examples.get(sku="EJEMPLO-VITRINA"))
        call_command("ejemplos_tienda", borrar=True, stdout=open("/dev/null", "w"))
        used = Product.objects.get(sku="EJEMPLO-VITRINA")
        self.assertFalse(used.published or used.active)
        self.assertEqual(used.units.count(), 1)
        self.assertEqual(set(Product.objects.values_list("sku", flat=True)), before[0] | {used.sku})
        self.assertEqual(Equipment.objects.count(), before[1] + 1)
