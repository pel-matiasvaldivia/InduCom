import logging
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.urls import reverse
from django.utils import timezone

from apps.catalog.models import Product
from apps.core.models import Submission
from apps.core.services import notify_team
from apps.core.templatetags.fmt import qty
from apps.equipment.services import notify_due_maintenance
from apps.workshop.services import expire_quotes

log = logging.getLogger(__name__)


def run_daily():
    Submission.objects.filter(created_at__lt=timezone.now() - timedelta(days=90)).delete()
    notices = notify_due_maintenance()
    expired = expire_quotes()
    low = list(Product.objects.low_stock())
    if low:
        notify_team(
            f"{len(low)} producto{'s' if len(low) > 1 else ''} con stock bajo",
            "\n".join(f"• {p.name}: {qty(p.available)} (mínimo {qty(p.min_stock)})" for p in low[:30]),
            reverse("panel:product_list") + "?bajo=1",
        )
    log.info("Diario: %s avisos de mantenimiento, %s presupuestos vencidos, %s con stock bajo", notices, expired, len(low))


class Command(BaseCommand):
    help = "Ejecuta ahora las revisiones diarias (mantenimientos, presupuestos y stock)."

    def handle(self, *args, **options):
        run_daily()
