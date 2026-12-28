from django import forms
from django.contrib.auth.password_validation import validate_password

from apps.core.forms import StyledMixin
from apps.core.models import Lead, User
from apps.customers.models import Customer
from apps.sales import mercadopago
from apps.sales.models import Order


class ContactForm(StyledMixin, forms.ModelForm):
    website = forms.CharField(required=False, widget=forms.TextInput(attrs={"tabindex": "-1", "autocomplete": "off"}))

    class Meta:
        model = Lead
        fields = ["name", "company", "email", "phone", "topic", "message"]

    @property
    def is_spam(self):
        return bool(self.cleaned_data.get("website"))


class RegisterForm(forms.Form):
    name = forms.CharField(label="Nombre y apellido", max_length=120)
    company = forms.CharField(label="Empresa o razón social", max_length=160, required=False)
    cuit = forms.CharField(label="CUIT / DNI", max_length=20, required=False)
    tax_condition = forms.ChoiceField(label="Condición ante IVA", choices=Customer.Tax.choices)
    email = forms.EmailField(label="Correo")
    phone = forms.CharField(label="Teléfono", max_length=40)
    password = forms.CharField(
        label="Contraseña", widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
        help_text="Al menos 10 caracteres.",
    )

    def clean_email(self):
        email = self.cleaned_data["email"].lower()
        if User.objects.filter(email=email).exists():
            raise forms.ValidationError("Ya hay una cuenta con ese correo. Ingresá o restablecé tu contraseña.")
        return email

    def clean_password(self):
        validate_password(self.cleaned_data["password"])
        return self.cleaned_data["password"]


class CheckoutForm(StyledMixin, forms.ModelForm):
    class Meta:
        model = Order
        fields = ["delivery", "shipping_address", "contact_phone", "payment_method", "notes"]
        widgets = {"delivery": forms.RadioSelect, "payment_method": forms.RadioSelect}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["delivery"].choices = Order.Delivery.choices
        methods = Order.PaymentMethod
        self.fields["payment_method"].choices = [
            c for c in methods.choices if c[0] != methods.ONLINE or mercadopago.enabled()
        ]
        self.fields["contact_phone"].required = True

    def clean(self):
        data = super().clean()
        if data.get("delivery") == Order.Delivery.SHIP and not data.get("shipping_address"):
            self.add_error("shipping_address", "Indicá a dónde enviamos el pedido.")
        return data


class AnswerForm(forms.Form):
    name = forms.CharField(label="Tu nombre y apellido", max_length=160)
    note = forms.CharField(label="Comentario", required=False, max_length=1000, widget=forms.Textarea(attrs={"rows": 2}))
