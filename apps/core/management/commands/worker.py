import logging
import signal
import threading

from django.core.management.base import BaseCommand
from django.db import close_old_connections
from django.utils import timezone

from apps.core.models import JobRun
from apps.core.services import send_pending_emails

from .daily import run_daily

log = logging.getLogger(__name__)
DAILY_HOUR = 8


class Command(BaseCommand):
    help = "Despacha correos en cola y corre las revisiones diarias (desde las 8 h)."

    def handle(self, *args, **options):
        stop = threading.Event()
        for sig in (signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, lambda *_: stop.set())
        log.info("Worker iniciado")
        while not stop.is_set():
            close_old_connections()
            for job in (self.daily, send_pending_emails):
                try:
                    job()
                except Exception:
                    log.exception("Falló una tarea del worker; se reintenta en el próximo ciclo")
            stop.wait(20)

    @staticmethod
    def daily():
        now = timezone.localtime()
        if now.hour < DAILY_HOUR or JobRun.objects.filter(name="diario", last_date__gte=now.date()).exists():
            return
        run_daily()
        JobRun.objects.update_or_create(name="diario", defaults={"last_date": now.date()})
