import os

from django.core.management.base import BaseCommand

from apps.core.models import Company, User


# Datos publicados en inducom.com.ar; se cargan una sola vez y se editan en Panel > Empresa
COMPANY = {
    "phone": "+54 9 261 651-0200",
    "whatsapp": "5492616510200",
    "address": "J. A. Maza (Norte) 3536, local 8, Maipú, Mendoza",
    "location": "https://maps.app.goo.gl/qXuMQ4xGdBJquAXb8",
    "latitude": -32.9440636,
    "longitude": -68.7846397,
    "google_rating": "4.9",  # al 28/12/2026
    "google_url": "https://maps.app.goo.gl/qXuMQ4xGdBJquAXb8",
    "google_place": "INDUCOM Equipamientos y Taller De Maquinarias Alimenticias, J. A. Maza 3536, Maipú, Mendoza",
    "hours": "Lunes a viernes de 8:30 a 17:00, sábados de 8:30 a 12:30",
}


class Command(BaseCommand):
    help = "Crea los datos mínimos: empresa y primer administrador."

    def handle(self, *args, **options):
        Company.objects.get_or_create(pk=1, defaults=COMPANY)
        email, password = os.environ.get("ADMIN_EMAIL"), os.environ.get("ADMIN_PASSWORD")
        if User.objects.filter(role=User.Role.ADMIN).exists():
            return
        if not email or not password:
            self.stderr.write("No hay administrador: definí ADMIN_EMAIL y ADMIN_PASSWORD en .env")
            return
        User.objects.create_superuser(email, password, first_name="Administración")
        self.stdout.write(f"Administrador creado: {email}")
