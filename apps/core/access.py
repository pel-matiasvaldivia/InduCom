from functools import wraps

from django.contrib import messages
from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect

from .models import User
from .services import BusinessError

ADMIN, ACCOUNTING, SALES, TECH = User.Role.ADMIN, User.Role.ACCOUNTING, User.Role.SALES, User.Role.TECH
OFFICE = (ADMIN, SALES)
BILLING = (ADMIN, SALES, ACCOUNTING)
WORKSHOP = (ADMIN, SALES, TECH)

# El técnico no usa el panel: los avisos y el QR lo llevan a la pantalla equivalente de su aplicación
TECH_SCREENS = {
    "dashboard": "taller:home", "service_detail": "taller:order", "equipment_detail": "taller:equipment",
    "maintenance": "taller:maintenance",
}


def team(*roles):
    """Restringe una vista a roles internos: por defecto, la oficina. El superadmin siempre entra."""
    allowed = set(roles or OFFICE) | {ADMIN}

    def decorator(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return redirect_to_login(request.get_full_path())
            if request.user.role not in allowed:
                match = request.resolver_match
                if request.user.role == TECH and match.namespace == "panel" and match.url_name in TECH_SCREENS:
                    return redirect(TECH_SCREENS[match.url_name], **kwargs)
                raise PermissionDenied
            return view(request, *args, **kwargs)

        return wrapper

    return decorator


def customer_required(view):
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path())
        if request.user.is_team:
            return redirect("panel:dashboard")
        if not request.user.customer_id:
            raise PermissionDenied
        return view(request, *args, **kwargs)

    return wrapper


def run(request, action, success=""):
    """Ejecuta una operación y traduce las reglas de negocio a un mensaje."""
    try:
        result = action()
    except BusinessError as exc:
        messages.error(request, str(exc))
        return None
    if success:
        messages.success(request, success)
    return result if result is not None else True
