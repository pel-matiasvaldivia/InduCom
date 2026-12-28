from django.conf import settings

from .models import Company


def site(request):
    data = {
        "company": Company.get(),
        "online_payments": bool(settings.MP_ACCESS_TOKEN and settings.MP_WEBHOOK_SECRET),
    }
    user = getattr(request, "user", None)
    if user and user.is_authenticated:
        data["unread_count"] = user.notifications.filter(read_at=None).count()
    data["cart_count"] = sum(request.session.get("cart", {}).values()) if hasattr(request, "session") else 0
    return data


def panel_nav(request):
    """Menú del panel filtrado por rol."""
    match = getattr(request, "resolver_match", None)
    if not match or match.namespace != "panel":
        return {}
    from django.urls import reverse

    from apps.panel.sections import NAV

    current = match.url_name.rsplit("_", 1)[0]
    if current == "invoice":
        current = "billing"
    groups = []
    for title, items in NAV:
        links = [
            (reverse(f"panel:{key}" if key in ("maintenance", "company", "billing") else f"panel:{key}_list"), label, key == current)
            for key, label, roles in items if request.user.is_authenticated and request.user.role in roles
        ]
        if links:
            groups.append((title, links))
    return {"nav_groups": groups}
