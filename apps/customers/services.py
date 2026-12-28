from django.contrib.auth.tokens import default_token_generator
from django.db import transaction
from django.urls import reverse
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from apps.core.models import User
from apps.core.services import BusinessError, notify_team, queue_email

from .models import Customer


def _password_link(user):
    uid = urlsafe_base64_encode(force_bytes(user.pk))
    return reverse("password_reset_confirm", args=[uid, default_token_generator.make_token(user)])


@transaction.atomic
def invite_to_portal(customer, email, name=""):
    """Crea (o reinvita) el acceso del cliente; la contraseña la elige él."""
    email = email.strip().lower()
    user = User.objects.filter(email=email).first()
    if user and user.customer_id != customer.pk:
        raise BusinessError("Ese correo ya pertenece a otro usuario del sistema.")
    if user is None:
        user = User.objects.create_user(email, None, first_name=name[:150], customer=customer)
    queue_email(
        email, "Tu acceso al portal de Inducom",
        "Desde el portal podés ver tus equipos, sus mantenimientos, las órdenes de servicio y los presupuestos.\n\n"
        "Elegí tu contraseña con el siguiente enlace.",
        _password_link(user), "Elegir contraseña",
    )
    return user


@transaction.atomic
def register_customer(data):
    """Alta desde la tienda. Nunca se vincula sola a un cliente existente:
    el correo no está verificado, así que la unión la decide el equipo."""
    email = data["email"].lower()
    twin = Customer.objects.filter(email__iexact=email).first()
    if not twin and data.get("cuit"):
        twin = Customer.objects.filter(cuit=data["cuit"]).first()
    customer = Customer.objects.create(
        name=data["company"] or data["name"], cuit=data.get("cuit", ""), email=email, phone=data["phone"],
        tax_condition=data["tax_condition"],
    )
    user = User.objects.create_user(
        email, data["password"], first_name=data["name"], phone=data["phone"], customer=customer
    )
    notify_team(
        f"Nuevo cliente registrado: {customer}",
        f"Podría ser el mismo que «{twin}». Si es así, reasigná su usuario a ese cliente." if twin else email,
        reverse("panel:customer_detail", args=[customer.pk]),
    )
    return user
