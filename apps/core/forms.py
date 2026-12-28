from django import forms
from django.core.cache import cache
from django.contrib.auth.forms import AuthenticationForm, PasswordResetForm
from django.core.exceptions import ValidationError
from django.urls import reverse

from .models import User
from .services import queue_email


class LookupWidget(forms.Widget):
    """Buscador con autocompletado para relaciones con muchos registros."""

    template_name = "includes/lookup.html"

    def __init__(self, source, attrs=None, route="panel:lookup"):
        self.source, self.route = source, route
        self.choices = []
        super().__init__(attrs)

    @property
    def is_hidden(self):
        return False

    def get_context(self, name, value, attrs):
        context = super().get_context(name, value, attrs)
        label = ""
        queryset = getattr(self.choices, "queryset", None)
        if value and queryset is not None:
            try:
                found = queryset.filter(pk=value).first()
            except (TypeError, ValueError):
                found = None
            label = str(found) if found else ""
        context["widget"].update(label=label, url=reverse(self.route, args=[self.source]))
        return context


class StyledMixin:
    """Fechas nativas y textareas compactas en todos los formularios."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            if isinstance(field, forms.DateField):
                field.widget = forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")
                field.input_formats = ["%Y-%m-%d"]
            elif isinstance(field.widget, forms.Textarea):
                # Django define 10 filas por defecto; se respetan las indicadas a mano
                if str(field.widget.attrs.get("rows")) == "10":
                    field.widget.attrs["rows"] = 3


class MultipleFileInput(forms.ClearableFileInput):
    allow_multiple_selected = True


class MultipleFileField(forms.FileField):
    """Varios archivos por campo; cada uno pasa por los validadores."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("widget", MultipleFileInput())
        super().__init__(*args, **kwargs)

    def clean(self, data, initial=None):
        files = data if isinstance(data, (list, tuple)) else [data]
        return [super(MultipleFileField, self).clean(f, initial) for f in files] if files else [
            super().clean(None, initial)
        ]


class LoginForm(AuthenticationForm):
    MAX_FAILURES, WINDOW = 8, 15 * 60

    def _key(self):
        forwarded = self.request.META.get("HTTP_X_FORWARDED_FOR", "").split(",")[-1].strip()
        ip = forwarded or self.request.META.get("REMOTE_ADDR", "")
        return f"login:{ip}:{self.cleaned_data.get('username', '')[:100].lower()}".replace(" ", "")

    def clean(self):
        if "username" in self.cleaned_data:
            self.cleaned_data["username"] = self.cleaned_data["username"].strip().lower()
        key = self._key()
        failures = cache.get(key, 0)
        if failures >= self.MAX_FAILURES:
            raise ValidationError("Demasiados intentos. Esperá 15 minutos y volvé a probar.")
        try:
            data = super().clean()
        except ValidationError:
            cache.set(key, failures + 1, self.WINDOW)
            raise
        cache.delete(key)
        return data


class ResetForm(PasswordResetForm):
    """Usa la cola de correos y admite usuarios invitados sin contraseña todavía."""

    def get_users(self, email):
        return User.objects.filter(email__iexact=email, is_active=True)

    def save(self, *args, **kwargs):
        from apps.customers.services import _password_link

        for user in self.get_users(self.cleaned_data["email"]):
            queue_email(
                user.email, "Restablecer tu contraseña",
                "Recibimos un pedido para cambiar tu contraseña. Si no fuiste vos, ignorá este correo.",
                _password_link(user), "Elegir contraseña",
            )


