from django.db import models
from django.utils import timezone

from apps.core.models import Destination


class Customer(Destination):
    class Tax(models.TextChoices):
        RI = "ri", "Responsable inscripto"
        MONO = "mono", "Monotributo"
        EXEMPT = "exento", "Exento"
        FINAL = "cf", "Consumidor final"

    name = models.CharField("razón social o nombre", max_length=160)
    cuit = models.CharField("CUIT / DNI", max_length=20, blank=True)
    tax_condition = models.CharField("condición ante IVA", max_length=8, choices=Tax.choices, default=Tax.RI)
    email = models.EmailField("correo", blank=True)
    phone = models.CharField("teléfono", max_length=40, blank=True)
    address = models.CharField("dirección", max_length=200, blank=True)
    city = models.CharField("localidad", max_length=100, blank=True)
    province = models.CharField("provincia", max_length=60, blank=True)
    postal_code = models.CharField("código postal", max_length=12, blank=True)
    seller = models.ForeignKey(
        "core.User", verbose_name="vendedor asignado", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="portfolio",
    )
    receives_notifications = models.BooleanField("recibe avisos por correo", default=True)
    active = models.BooleanField("activo", default=True)
    notes = models.TextField("notas internas", blank=True)
    created_at = models.DateTimeField("alta", default=timezone.now, editable=False)

    class Meta:
        verbose_name = "cliente"
        ordering = ["name"]

    def __str__(self):
        return self.name

    @property
    def full_address(self):
        return ", ".join(p for p in (self.address, self.city, self.province, self.postal_code) if p)

    def notification_emails(self):
        emails = [self.email.lower()] if self.email and self.receives_notifications else []
        emails += [
            c.email.lower() for c in self.contacts.filter(receives_notifications=True).exclude(email="")
        ]
        return list(dict.fromkeys(emails))


class Contact(models.Model):
    customer = models.ForeignKey(Customer, on_delete=models.CASCADE, related_name="contacts")
    name = models.CharField("nombre", max_length=120)
    position = models.CharField("cargo", max_length=80, blank=True)
    email = models.EmailField("correo", blank=True)
    phone = models.CharField("teléfono", max_length=40, blank=True)
    receives_notifications = models.BooleanField("recibe avisos por correo", default=False)

    class Meta:
        verbose_name = "contacto"
        ordering = ["name"]

    def __str__(self):
        return self.name


class Site(Destination):
    customer = models.ForeignKey(Customer, on_delete=models.CASCADE, related_name="sites")
    name = models.CharField("nombre", max_length=120, help_text="Ej.: Planta 1, Sala de despostada")
    address = models.CharField("dirección", max_length=200, blank=True)
    city = models.CharField("localidad", max_length=100, blank=True)
    province = models.CharField("provincia", max_length=60, blank=True)

    class Meta:
        verbose_name = "planta"
        ordering = ["name"]

    def __str__(self):
        return self.name
