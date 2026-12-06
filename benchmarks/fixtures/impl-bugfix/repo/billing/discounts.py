from decimal import Decimal

from .errors import InvalidDiscount
from .rounding import round_money


def discount_amount(discount, subtotal, currency):
    """Absolute discount for ``subtotal``, rounded to the minor unit."""
    if discount.kind == "percent":
        if not Decimal(0) <= discount.value <= Decimal(100):
            raise InvalidDiscount("percent must be within 0..100")
        return round_money(subtotal * discount.value / Decimal(100), currency)
    if discount.kind == "fixed":
        if discount.value < 0:
            raise InvalidDiscount("fixed discount cannot be negative")
        return min(round_money(discount.value, currency), subtotal)
    raise InvalidDiscount("unknown discount kind: %s" % discount.kind)
