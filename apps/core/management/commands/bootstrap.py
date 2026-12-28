import os

from django.core.management.base import BaseCommand

from apps.core.models import Company, User


class Command(BaseCommand):
    help = "Crea los datos mínimos: empresa y primer administrador."

    def handle(self, *args, **options):
        Company.get()
        email, password = os.environ.get("ADMIN_EMAIL"), os.environ.get("ADMIN_PASSWORD")
        if User.objects.filter(role=User.Role.ADMIN).exists():
            return
        if not email or not password:
            self.stderr.write("No hay administrador: definí ADMIN_EMAIL y ADMIN_PASSWORD en .env")
            return
        User.objects.create_superuser(email, password, first_name="Administración")
        self.stdout.write(f"Administrador creado: {email}")
