"""Cobro con Mercado Pago (Checkout Pro).

El cliente paga en el sitio de Mercado Pago. Ni el aviso ni la URL de retorno se
toman como prueba de pago: sólo indican qué pago consultar en la API.
"""

import hashlib
import hmac
import json
import logging
import urllib.error
import urllib.request
import uuid
from decimal import Decimal

from django.conf import settings
from django.urls import reverse

from apps.core.models import Company
from apps.core.services import BusinessError, absolute
from apps.workshop.models import ServiceOrder

from .models import Order
from .services import register_online_payment

log = logging.getLogger(__name__)
API = "https://api.mercadopago.com"
KINDS = {"pedido": Order, "orden": ServiceOrder}


class GatewayError(Exception):
    """Mercado Pago no respondió o rechazó la solicitud."""

    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


def enabled():
    return bool(settings.MP_ACCESS_TOKEN and settings.MP_WEBHOOK_SECRET)


def _call(method, path, payload=None):
    request = urllib.request.Request(
        f"{API}{path}", method=method, data=json.dumps(payload).encode() if payload is not None else None,
        headers={"Authorization": f"Bearer {settings.MP_ACCESS_TOKEN}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        detail = exc.read(500).decode(errors="replace")
        raise GatewayError(f"{method} {path}: {exc.code} {detail}", exc.code) from exc
    except (OSError, ValueError) as exc:
        raise GatewayError(f"{method} {path}: {exc}") from exc


def _reference(target):
    kind = next(name for name, model in KINDS.items() if isinstance(target, model))
    return f"{kind}-{target.token}"


def _find(reference):
    kind, _, token = (reference or "").partition("-")
    try:
        return KINDS[kind].objects.get(token=uuid.UUID(token))
    except (KeyError, ValueError, KINDS["pedido"].DoesNotExist, KINDS["orden"].DoesNotExist):
        return None


def payment_link(target):
    """Crea la preferencia por el saldo actual y devuelve a dónde enviar al cliente."""
    if not enabled():
        raise BusinessError("El pago en línea no está habilitado.")
    if not target.can_pay_online:
        raise BusinessError("No hay un saldo para pagar en línea.")
    payload = {
        "items": [{
            "id": target.number, "title": f"{Company.get().name} {target.number}", "quantity": 1,
            "currency_id": "ARS", "unit_price": float(target.balance),
        }],
        "external_reference": _reference(target),
    }
    if settings.SITE_URL.startswith("https://"):  # Mercado Pago no admite direcciones locales
        back = absolute(reverse("payment_return"))
        payload.update(back_urls={"success": back, "pending": back, "failure": back}, auto_return="approved")
    link = _call("POST", "/checkout/preferences", payload).get("init_point", "")
    if not link.startswith("https://"):
        raise GatewayError("La preferencia no trajo un enlace de pago")
    return link


def valid_signature(headers, data_id):
    parts = dict(
        (key.strip(), value.strip())
        for key, sep, value in (p.partition("=") for p in headers.get("x-signature", "").split(",")) if sep
    )
    if not parts.get("ts") or not parts.get("v1"):
        return False
    request_id = headers.get("x-request-id", "")
    manifest = (
        (f"id:{data_id.lower()};" if data_id else "")
        + (f"request-id:{request_id};" if request_id else "") + f"ts:{parts['ts']};"
    )
    expected = hmac.new(settings.MP_WEBHOOK_SECRET.encode(), manifest.encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected.encode(), parts["v1"].encode())


def _collected(payment):
    """Importe que hoy está cobrado, o None si el estado todavía no define nada."""
    amount = Decimal(str(payment["transaction_amount"]))
    status = payment.get("status")
    if status == "approved":
        return amount - Decimal(str(payment.get("transaction_amount_refunded") or 0))
    if status == "charged_back":  # reimbursed: el contracargo se resolvió a favor del vendedor
        return amount if payment.get("status_detail") == "reimbursed" else Decimal(0)
    if status in ("refunded", "cancelled"):
        return Decimal(0)
    return None


def sync_payment(payment_id):
    """Consulta el pago y deja registrado lo cobrado. Se puede repetir sin duplicar.

    Devuelve (documento, estado); documento es None si el pago no es de este sistema.
    """
    payment = _call("GET", f"/v1/payments/{int(payment_id)}")
    target = _find(payment.get("external_reference"))
    status = payment.get("status", "")
    if target is None:
        log.warning("Mercado Pago: el pago %s no corresponde a ningún documento", payment_id)
        return None, status
    if payment.get("currency_id") != "ARS":
        log.error("Mercado Pago: el pago %s no está en pesos; no se registró", payment_id)
        return target, status
    collected = _collected(payment)
    if collected is not None:
        register_online_payment(target, str(payment_id), collected)
    return target, status
