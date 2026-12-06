from decimal import ROUND_HALF_UP

from .currency import minor_unit


def round_money(amount, currency):
    """Round to the currency minor unit (half up)."""
    return amount.quantize(minor_unit(currency), rounding=ROUND_HALF_UP)
