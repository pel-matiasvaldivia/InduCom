from decimal import Decimal
from pathlib import Path

from django.apps import apps
from django.core.files import File
from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import ProtectedError

from apps.catalog.models import Category, Product, ProductImage, StockMovement
from apps.catalog.services import move_stock
from apps.equipment.models import Equipment, EquipmentEvent
from apps.equipment.services import add_event

PREFIX = "EJEMPLO-"
NOTE = "Producto de ejemplo para mostrar cómo se ve la tienda: el precio y los datos no son reales."
# código, nombre, categoría, ícono, condición, precio neto, foto, resumen, unidades (None = por cantidad)
EXAMPLES = [
    ("CORTADORA", "Cortadora de fiambres", "Cortadoras y picadoras", "cuchillo", "nuevo", "1000", "cortadora", "Publicada con precio y dos unidades con número de serie.", 2),
    ("SIERRA", "Sierra sinfín para carnicería", "Sierras", "sierra", "reacondicionado", "1500", "sierra", "Equipo reacondicionado: una sola unidad, con su historial.", 1),
    ("PICADORA", "Picadora de carne", "Cortadoras y picadoras", "cuchillo", "nuevo", "800", "picadora", "Se controla por cantidad, sin número de serie.", None),
    ("VITRINA", "Vitrina exhibidora", "Exhibición", "repuesto", "nuevo", None, "vitrina", "Sin precio cargado: la tienda muestra «Consultar precio».", 1),
]


class Command(BaseCommand):
    help = "Publica cuatro productos de ejemplo con fotos de Inducom. Con --borrar, los quita."

    def add_arguments(self, parser):
        parser.add_argument("--borrar", action="store_true", help="Quita los productos de ejemplo")

    def handle(self, *args, borrar=False, **options):
        self.remove() if borrar else self.load()

    @transaction.atomic
    def load(self):
        folder = Path(apps.get_app_config("catalog").path) / "ejemplos"
        for code, name, category, icon, condition, price, photo, summary, units in EXAMPLES:
            sku = PREFIX + code
            if Product.objects.filter(sku=sku).exists():
                self.stdout.write(f"{sku}: ya estaba cargado")
                continue
            group = Category.objects.filter(name=category).first() or Category.objects.create(name=category, icon=icon)
            product = Product.objects.create(
                sku=sku, name=f"{name} (ejemplo)", kind=Product.Kind.MACHINE, condition=condition, category=group,
                price=Decimal(price) if price else None, summary=summary, description=NOTE, serialized=units is not None,
                published=True,
            )
            with open(folder / f"{photo}.jpg", "rb") as image:
                ProductImage.objects.create(product=product, image=File(image, name=f"ejemplo-{photo}.jpg"))
            if units is None:
                move_stock(product, Decimal(3), StockMovement.Reason.PURCHASE, "Ejemplo")
            for n in range(units or 0):
                unit = Equipment.objects.create(
                    product=product, name=product.name, kind=product.kind, condition=condition,
                    serial_number=f"{sku}-{n + 1}", status=Equipment.Status.AVAILABLE,
                )
                add_event(unit, EquipmentEvent.Kind.CREATED, "Ingreso al stock", visible=False)
            self.stdout.write(f"{sku}: publicado")

    def remove(self):
        for product in Product.objects.filter(sku__startswith=PREFIX):
            files = [(i.image.storage, i.image.name) for i in product.images.all()]
            try:
                with transaction.atomic():
                    product.movements.all().delete()
                    product.units.all().delete()
                    product.delete()
            except ProtectedError:
                Product.objects.filter(pk=product.pk).update(published=False, active=False)
                self.stdout.write(f"{product.sku}: figura en ventas u órdenes, así que quedó oculto e inactivo")
                continue
            for storage, name in files:
                storage.delete(name)
            self.stdout.write(f"{product.sku}: borrado")
