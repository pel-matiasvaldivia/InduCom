from django.db import transaction

from apps.core.services import BusinessError
from apps.core.templatetags.fmt import qty

from .models import Product, StockMovement


@transaction.atomic
def move_stock(product, quantity, reason, reference="", user=None):
    """Único punto que modifica existencias. `quantity` lleva signo."""
    locked = Product.objects.select_for_update().get(pk=product.pk)
    if locked.serialized:
        raise BusinessError(f"{locked.name} se controla por unidad: registrá sus equipos en lugar de mover stock.")
    if quantity == 0:
        raise BusinessError("La cantidad no puede ser cero.")
    balance = locked.stock + quantity
    if balance < 0:
        raise BusinessError(f"Stock insuficiente de {locked.name}: hay {qty(locked.stock)}.")
    locked.stock = balance
    locked.save(update_fields=["stock"])
    product.stock = balance
    return StockMovement.objects.create(
        product=locked, quantity=quantity, balance=balance, reason=reason, reference=reference, user=user
    )
