from datetime import timedelta
from decimal import Decimal

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone
from django.utils.crypto import get_random_string

from apps.catalog.models import Brand, Category, Product, StockMovement
from apps.catalog.services import move_stock
from apps.core.models import User
from apps.customers.models import Contact, Customer, Site
from apps.equipment.models import Equipment, EquipmentEvent, MaintenancePlan, PlanTask
from apps.equipment.services import add_event, sync_schedules
from apps.sales import services as sales
from apps.sales.models import Invoice, Order, Payment
from apps.shipping import services as shipping
from apps.shipping.models import Carrier, Shipment
from apps.workshop import services as workshop
from apps.workshop.models import Quote, QuoteLine, ServiceLine, ServiceOrder

CATEGORIES = [
    ("Sierras", "Corte de canales, cuartos y hueso", "sierra"),
    ("Cuchillos circulares", "Recuperación, desgrase y prolijado", "cuchillo"),
    ("Insensibilizado", "Equipos y accesorios para noqueo", "insensibilizado"),
    ("Tijeras y pinzas", "Corte de patas, manos y cuernos", "pinza"),
    ("Elevación", "Aparejos y guinches para playa de faena", "elevacion"),
    ("Repuestos", "Hojas, sellos, rodamientos y mangueras", "repuesto"),
]
# sku, nombre, tipo, condición, categoría, precio neto, resumen, ficha, unidades o stock
EQUIPMENT = [
    ("DEMO-SC-01", "Sierra de canal neumática", "herramienta", "nuevo", "Sierras", "8450000",
     "Para división de medias reses en playa de faena.", "Accionamiento: neumático\nUso: división de canales", 2),
    ("DEMO-SF-02", "Sierra sinfín de mesa", "maquina", "reacondicionado", "Sierras", "5200000",
     "Revisada en taller, con volantes y guías nuevos.", "Accionamiento: eléctrico trifásico\nUso: corte de hueso y congelado", 1),
    ("DEMO-CC-03", "Cuchillo circular neumático", "herramienta", "nuevo", "Cuchillos circulares", "2980000",
     "Para recuperación de carne y desgrase.", "Accionamiento: neumático\nUso: despostada", 3),
    ("DEMO-CC-04", "Cuchillo circular con motor flexible", "herramienta", "reacondicionado", "Cuchillos circulares", "1750000",
     "Motor y eje flexible revisados.", "Accionamiento: eléctrico con eje flexible", 1),
    ("DEMO-NQ-05", "Noqueador neumático", "herramienta", "nuevo", "Insensibilizado", None,
     "Para cajón de noqueo, con línea de aire dedicada.", "Accionamiento: neumático", 1),
    ("DEMO-CP-06", "Cortapatas hidráulico", "herramienta", "reacondicionado", "Tijeras y pinzas", "6900000",
     "Cilindro resellado y cuchillas afiladas.", "Accionamiento: hidráulico\nUso: patas y manos", 1),
    ("DEMO-AP-07", "Aparejo eléctrico para playa de faena", "maquina", "nuevo", "Elevación", "4100000",
     "Para elevación en ambientes húmedos.", "Accionamiento: eléctrico trifásico", 2),
]
SPARES = [
    ("DEMO-R-101", "Hoja para sierra sinfín", "38000", 24, 10), ("DEMO-R-102", "Kit de sellos para herramienta neumática", "64500", 6, 4),
    ("DEMO-R-103", "Rodamiento sellado", "21800", 3, 8), ("DEMO-R-104", "Cuchilla circular", "96000", 12, 5),
    ("DEMO-R-105", "Manguera de aire por metro", "9400", 60, 20),
]


class Command(BaseCommand):
    help = "Carga datos de demostración (sólo en una base sin clientes ni productos)."

    def add_arguments(self, parser):
        parser.add_argument("--password", help="Contraseña para los usuarios de demostración (si falta, se genera)")
        parser.add_argument("--basica", action="store_true", help="Sin ventas ni trabajos terminados")

    @transaction.atomic
    def handle(self, *args, password=None, basica=False, **options):
        password = password or get_random_string(14)
        if Customer.objects.exists() or Product.objects.exists():
            raise CommandError("La base ya tiene datos: no se cargó la demostración.")
        today = timezone.localdate()
        seller = User.objects.create_user("ventas@demo.example", password, first_name="Vera", last_name="Demo", role=User.Role.SALES)
        tech = User.objects.create_user("tecnico@demo.example", password, first_name="Tomás", last_name="Demo", role=User.Role.TECH)

        User.objects.create_user("contable@demo.example", password, first_name="Carla", last_name="Demo", role=User.Role.ACCOUNTING)

        categories = {
            name: Category.objects.update_or_create(name=name, defaults={"description": text, "icon": icon, "position": i})[0]
            for i, (name, text, icon) in enumerate(CATEGORIES)
        }
        brand = Brand.objects.create(name="Marca demo")
        plan = MaintenancePlan.objects.create(
            name="Herramienta neumática", description="Uso intensivo en línea de faena o despostada."
        )
        for name, days, text in [
            ("Lubricación y control de filtros de aire", 30, "Verificar presión y purga del filtro."),
            ("Control de desgaste, filo y sellos", 90, "Medir juego y reemplazar sellos si hay pérdida."),
            ("Desarme y revisión completa en taller", 365, "Requiere envío al taller."),
        ]:
            PlanTask.objects.create(plan=plan, name=name, interval_days=days, instructions=text)

        products = {}
        for i, (sku, name, kind, condition, category, price, summary, specs, units) in enumerate(EQUIPMENT):
            product = products[sku] = Product.objects.create(
                sku=sku, name=name, kind=kind, condition=condition, category=categories[category], brand=brand,
                price=Decimal(price) if price else None, summary=summary, specs=specs, serialized=True, published=True,
                featured=i in (0, 1, 2, 5), maintenance_plan=plan, warranty_months=6 if condition == "nuevo" else 3,
            )
            for n in range(units):
                unit = Equipment.objects.create(
                    product=product, name=name, kind=kind, brand=brand, condition=condition,
                    serial_number=f"{sku}-{n + 1}", status=Equipment.Status.AVAILABLE,
                )
                add_event(unit, EquipmentEvent.Kind.CREATED, "Ingreso al stock", visible=False)
        for sku, name, price, stock, minimum in SPARES:
            product = products[sku] = Product.objects.create(
                sku=sku, name=name, kind="repuesto", category=categories["Repuestos"], brand=brand, price=Decimal(price),
                published=True, min_stock=minimum, location="Estante A",
            )
            move_stock(product, Decimal(stock), StockMovement.Reason.PURCHASE, "Carga inicial")
        products["DEMO-R-101"].compatible_with.add(products["DEMO-SF-02"])
        products["DEMO-R-104"].compatible_with.add(products["DEMO-CC-03"], products["DEMO-CC-04"])

        customer = Customer.objects.create(
            name="Frigorífico Demo S.A.", cuit="30-00000000-0", email="compras@demo.example", phone="000 000-0000",
            address="Ruta 0 km 0", city="San Rafael", province="Mendoza", seller=seller,
            latitude=-34.6178, longitude=-68.3356,
        )
        Contact.objects.create(
            customer=customer, name="Jefatura de mantenimiento", position="Mantenimiento",
            email="mantenimiento@demo.example", receives_notifications=True,
        )
        site = Site.objects.create(customer=customer, name="Planta principal", city="San Rafael", province="Mendoza",
                                   latitude=-34.6178, longitude=-68.3356)
        User.objects.create_user("cliente@demo.example", password, first_name="Clara", last_name="Demo", customer=customer)
        Carrier.objects.create(name="Transporte demo")

        owned = []
        for name, serial, age in [
            ("Sierra de canal neumática", "DEMO-C-1", 85), ("Cuchillo circular neumático", "DEMO-C-2", 20),
            ("Descueradora de mesa", "DEMO-C-3", 5),
        ]:
            item = Equipment.objects.create(
                name=name, serial_number=serial, brand=brand, customer=customer, site=site, location="Playa de faena",
                maintenance_plan=plan, acquired_on=today - timedelta(days=age),
            )
            add_event(item, EquipmentEvent.Kind.CREATED, "Equipo registrado")
            sync_schedules(item)
            for schedule in item.schedules.all():
                schedule.start = item.acquired_on
                schedule.compute_due()
                schedule.save()
            owned.append(item)

        order = workshop.create_order(ServiceOrder(
            equipment=owned[0], reported_issue="Pierde fuerza y hace ruido al cortar.", priority="alta", technician=tech,
            accessories="Manguera y acople", promised_for=today + timedelta(days=5),
        ), tech)
        order.diagnosis = "Sellos gastados y rodamiento con juego."
        order.save()
        quote = Quote.objects.create(
            customer=customer, service_order=order, title="Reparación de sierra de canal", author=seller,
            valid_until=today + timedelta(days=15), delivery_time="5 días hábiles", payment_terms="Contado contra entrega",
        )
        for sku, amount in (("DEMO-R-102", 1), ("DEMO-R-103", 2)):
            QuoteLine.objects.create(quote=quote, product=products[sku], description=products[sku].name,
                                     quantity=amount, unit_price=products[sku].price)
        QuoteLine.objects.create(quote=quote, description="Mano de obra", quantity=4, unit_price=Decimal("45000"))
        workshop.send_quote(quote, seller)
        workshop.create_order(ServiceOrder(
            equipment=owned[1], reported_issue="Vibra al arrancar.", kind=ServiceOrder.Kind.REPAIR,
        ), status=ServiceOrder.Status.REQUESTED)
        if not basica:
            self._activity(customer, products, owned[2], seller, tech, brand, plan)
        self.stdout.write("Demostración cargada. Usuarios: ventas@, contable@, tecnico@ y cliente@demo.example")
        self.stdout.write(f"Contraseña: {password}")

    def _activity(self, customer, products, unit, seller, tech, brand, plan):
        """Ventas, cobros, envíos y un service terminado, para ver las pantallas con contenido."""
        today = timezone.localdate()
        other = Customer.objects.create(
            name="Carnes Demo S.R.L.", cuit="30-00000001-0", email="planta@demo.example", phone="000 000-0001",
            address="Calle Demo 100", city="San Luis", province="San Luis", seller=seller,
            latitude=-33.3021, longitude=-66.3369,
        )
        first = sales.place_cart_order(Order(customer=customer), [(products["DEMO-R-101"], 4), (products["DEMO-R-104"], 1)], seller)
        sales.register_invoice(first, Invoice(kind="fa", number="0001-00000101", amount=first.total), seller)
        sales.register_payment(first, Payment(amount=first.total, method="transferencia"), seller)
        shipment = shipping.create_shipment(Shipment(
            customer=customer, order=first, carrier=Carrier.objects.get(), tracking_number="DEMO-0001",
            address=customer.address, packages=2,
        ), seller)
        shipping.add_event(shipment, Shipment.Status.DISPATCHED, "Taller", "", seller)
        shipping.add_event(shipment, Shipment.Status.TRANSIT, "Centro de distribución", "", seller)
        second = sales.place_cart_order(Order(customer=other), [(products["DEMO-CC-03"], 1)], seller)
        sales.register_payment(second, Payment(amount=Decimal("1500000"), method="transferencia"), seller)

        done = workshop.create_order(ServiceOrder(
            equipment=unit, kind=ServiceOrder.Kind.PREVENTIVE, reported_issue="Mantenimiento programado.", technician=tech,
        ), tech)
        done.diagnosis = "Desgaste normal. Rodillo y cuchilla en condiciones."
        done.work_done = "Limpieza, lubricación, afilado de cuchilla y prueba en banco."
        done.save()
        done.tasks.update(done=True)
        workshop.add_line(done, ServiceLine(
            product=products["DEMO-R-103"], kind="repuesto", description="Rodamiento sellado", quantity=1,
            unit_price=products["DEMO-R-103"].price,
        ), tech)
        workshop.add_line(done, ServiceLine(
            kind="mano_obra", description="Mano de obra", quantity=2, unit_price=Decimal("45000"),
        ), tech)
        workshop.change_status(done, ServiceOrder.Status.DELIVERED, tech)

        press = Equipment.objects.create(
            name="Prensa de panceta", serial_number="DEMO-C-4", brand=brand, customer=other, maintenance_plan=plan, acquired_on=today,
        )
        add_event(press, EquipmentEvent.Kind.CREATED, "Equipo registrado")
        sync_schedules(press)
        repair = workshop.create_order(ServiceOrder(
            equipment=press, reported_issue="Pérdida de aceite en el cilindro.", technician=tech,
            promised_for=today + timedelta(days=3),
        ), tech)
        workshop.change_status(repair, ServiceOrder.Status.DIAGNOSIS, tech)
