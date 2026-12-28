from decimal import Decimal

from django import template

register = template.Library()


def _group(value, places):
    text = f"{value:,.{places}f}"
    return text.replace(",", "_").replace(".", ",").replace("_", ".")


@register.filter
def money(value):
    if value is None or value == "":
        return "—"
    return f"$\u00a0{_group(Decimal(value), 2)}"


@register.filter
def qty(value):
    """Cantidad sin decimales sobrantes: 2, 1,5."""
    if value is None or value == "":
        return "—"
    value = Decimal(value)
    if value == value.to_integral_value():
        return _group(value, 0)
    return _group(value, 2).rstrip("0")


TONES = {
    "ok": {"operativo", "disponible", "aprobada", "aprobado", "lista", "entregada", "entregado", "al_dia",
           "confirmado", "enviado_mail", "cerrada", "pagado"},
    "warn": {"en_taller", "espera_aprobacion", "espera_repuestos", "proximo", "reservado", "pendiente",
             "parcial", "nueva", "solicitada", "alta"},
    "bad": {"vencido", "vencida", "baja", "fuera_servicio", "rechazado", "cancelada", "cancelado",
            "incidencia", "fallido", "urgente"},
    "info": {"ingresada", "diagnostico", "en_reparacion", "preparacion", "despachado", "en_transito",
             "enviado", "contactada"},
}


@register.filter
def tone(value):
    for name, values in TONES.items():
        if value in values:
            return name
    return "mute"


@register.simple_tag(takes_context=True)
def query(context, **changes):
    """Query string actual con cambios (paginación que conserva los filtros)."""
    params = context["request"].GET.copy()
    for key, value in changes.items():
        params[key] = value
    return "?" + params.urlencode()
