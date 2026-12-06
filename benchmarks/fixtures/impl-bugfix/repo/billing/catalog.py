from decimal import Decimal

from .models import LineItem

PRICES = {"widget": Decimal("19.99"), "gadget": Decimal("5.50")}


def make_item(sku, quantity, category="standard"):
    return LineItem(sku, PRICES[sku], quantity, category)
