from functools import wraps

from django.contrib import messages
from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect

from .models import User
from .services import BusinessError

ADMIN, SALES, TECH = User.Role.ADMIN, User.Role.SALES, User.Role.TECH
TEAM = (ADMIN, SALES, TECH)
OFFICE = (ADMIN, SALES)


def team(*roles):
    """Restringe una vista a roles internos. Administración siempre entra."""
    allowed = set(roles or TEAM) | {ADMIN}

    def decorator(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return redirect_to_login(request.get_full_path())
            if request.user.role not in allowed:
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
