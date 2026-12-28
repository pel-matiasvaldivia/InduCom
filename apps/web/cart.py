from apps.catalog.models import Product
from apps.sales.models import OrderLine

MAX_QTY = 999


class Cart:
    """Carrito en sesión: {id de producto: cantidad}. Precios y stock se leen siempre del catálogo."""

    def __init__(self, request):
        self.session = request.session
        self.data = self.session.get("cart", {})

    def set(self, product_id, quantity):
        key = str(product_id)
        if quantity > 0:
            self.data[key] = min(quantity, MAX_QTY)
        else:
            self.data.pop(key, None)
        self.session["cart"] = self.data

    def add(self, product_id, quantity):
        self.set(product_id, self.data.get(str(product_id), 0) + quantity)

    def clear(self):
        self.session["cart"] = {}

    def lines(self):
        products = (
            Product.objects.published().with_available().filter(pk__in=self.data.keys(), price__isnull=False)
            .select_related("category").prefetch_related("images")
        )
        rows = []
        for product in products:
            quantity = self.data[str(product.pk)]
            line = OrderLine(product=product, quantity=quantity, unit_price=product.price, vat_rate=product.vat_rate)
            rows.append({"product": product, "quantity": quantity, "line": line, "short": quantity > product.available})
        return rows
