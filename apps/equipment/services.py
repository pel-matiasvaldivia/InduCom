from datetime import timedelta

from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from apps.core.models import Company, User
from apps.core.services import notify_customer, notify_team

from .models import Equipment, EquipmentEvent, MaintenanceSchedule


def add_event(equipment, kind, title, detail="", user=None, order=None, visible=True):
    return EquipmentEvent.objects.create(
        equipment=equipment, kind=kind, title=title[:200], detail=detail, user=user, order=order, visible=visible
    )


@transaction.atomic
def sync_schedules(equipment):
    """Alinea los vencimientos con el plan asignado, conservando lo ya realizado."""
    tasks = list(equipment.maintenance_plan.tasks.all()) if equipment.maintenance_plan_id else []
    equipment.schedules.exclude(task__in=tasks).delete()
    current = {s.task_id: s for s in equipment.schedules.all()}
    for task in tasks:
        item = current.get(task.pk) or MaintenanceSchedule(
            equipment=equipment, start=timezone.localdate()
        )
        item.task = task
        item.compute_due()
        item.save()


def sync_plan(plan):
    for equipment in plan.equipment.all():
        sync_schedules(equipment)


def complete_task(schedule, date=None):
    schedule.last_done = date or timezone.localdate()
    schedule.compute_due()
    schedule.save()


def active_schedules():
    """Vencimientos que importan: equipos de clientes que siguen en uso."""
    return (
        MaintenanceSchedule.objects.filter(equipment__customer__isnull=False)
        .exclude(equipment__status=Equipment.Status.RETIRED)
        .select_related("equipment__customer", "task")
    )


@transaction.atomic
def notify_due_maintenance(today=None):
    """Un aviso por cliente con lo que vence y otro con lo vencido; no repite avisos."""
    today = today or timezone.localdate()
    limit = today + timedelta(days=Company.get().maintenance_notice_days)
    groups = {}
    for item in active_schedules().filter(next_due__lte=limit).select_for_update(of=("self",)):
        overdue = item.next_due < today
        field = "overdue_notified_for" if overdue else "upcoming_notified_for"
        if getattr(item, field) == item.next_due:
            continue
        setattr(item, field, item.next_due)
        item.save(update_fields=[field])
        groups.setdefault((item.equipment.customer, overdue), []).append(item)

    for (customer, overdue), items in groups.items():
        title = "Mantenimiento vencido" if overdue else "Mantenimiento próximo a vencer"
        verb = "venció el" if overdue else "vence el"
        body = "\n".join(
            f"• {i.equipment.code} {i.equipment.name}: {i.task.name} ({verb} {i.next_due:%d/%m/%Y})" for i in items
        )
        one = items[0].equipment if len({i.equipment_id for i in items}) == 1 else None
        notify_customer(
            customer, title, f"{body}\n\nPodés pedir el service desde tu cuenta.",
            reverse("portal_equipment_detail", args=[one.pk]) if one else reverse("portal_equipment"),
            "Ver mis equipos",
        )
        notify_team(
            f"{title}: {customer}", body, reverse("panel:maintenance"),
            roles=(User.Role.ADMIN, User.Role.SALES, User.Role.TECH),
        )
    return len(groups)
