import logging
from datetime import timedelta

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.db import transaction
from django.template.loader import render_to_string
from django.utils import timezone

from .models import Company, Notification, OutboundEmail, Sequence, User

log = logging.getLogger(__name__)


class BusinessError(Exception):
    """Operación rechazada por una regla de negocio; el mensaje se muestra al usuario."""


@transaction.atomic
def next_number(prefix):
    Sequence.objects.get_or_create(prefix=prefix)
    seq = Sequence.objects.select_for_update().get(prefix=prefix)
    seq.last += 1
    seq.save(update_fields=["last"])
    return f"{prefix}-{seq.last:06d}"


def absolute(path):
    return path if path.startswith("http") else f"{settings.SITE_URL}{path}"


def queue_email(to, subject, body, url="", label="Ver detalle"):
    OutboundEmail.objects.create(
        to=to, subject=subject[:200], body=body,
        action_url=absolute(url) if url else "", action_label=label if url else "",
    )


def notify_team(title, body="", url="", roles=(User.Role.ADMIN, User.Role.SALES), extra_user=None):
    users = set(User.objects.filter(is_active=True, role__in=roles))
    if extra_user and extra_user.is_active:
        users.add(extra_user)
    Notification.objects.bulk_create(Notification(user=u, title=title[:160], body=body, url=url) for u in users)


def notify_customer(customer, title, body, url, label="Ver detalle", email_url=None):
    """Aviso en el portal y correo a las direcciones habilitadas del cliente."""
    if customer is None:
        return
    Notification.objects.bulk_create(
        Notification(user=u, title=title[:160], body=body, url=url)
        for u in customer.users.filter(is_active=True, role=User.Role.CUSTOMER)
    )
    for address in customer.notification_emails():
        queue_email(address, title, body, email_url or url, label)


def send_pending_emails(limit=50):
    """Envía la cola. Cada correo se toma con bloqueo para tolerar varios workers."""
    sent = 0
    for _ in range(limit):
        with transaction.atomic():
            mail = (
                OutboundEmail.objects.select_for_update(skip_locked=True)
                .filter(status=OutboundEmail.Status.PENDING, next_attempt_at__lte=timezone.now())
                .order_by("next_attempt_at", "id").first()
            )
            if mail is None:
                break
            mail.attempts += 1
            context = {"mail": mail, "company": Company.get()}
            message = EmailMultiAlternatives(
                mail.subject, render_to_string("emails/message.txt", context), to=[mail.to]
            )
            message.attach_alternative(render_to_string("emails/message.html", context), "text/html")
            try:
                message.send()
            except Exception as exc:  # cualquier falla SMTP o de red se reintenta
                log.warning("No se pudo enviar el correo %s: %s", mail.pk, exc)
                mail.error = str(exc)[:1000]
                if mail.attempts >= mail.MAX_ATTEMPTS:
                    mail.status = mail.Status.FAILED
                else:
                    mail.next_attempt_at = timezone.now() + timedelta(minutes=2**mail.attempts)
            else:
                mail.status, mail.sent_at, mail.error = mail.Status.SENT, timezone.now(), ""
                sent += 1
            mail.save()
    return sent
