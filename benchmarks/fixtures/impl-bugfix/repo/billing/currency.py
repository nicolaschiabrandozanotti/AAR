from decimal import Decimal

from .errors import UnknownCurrency

EXPONENTS = {"USD": 2, "EUR": 2, "GBP": 2, "JPY": 0, "CLP": 0, "KWD": 3}


def exponent(code):
    """Number of decimal digits of the currency minor unit."""
    try:
        return EXPONENTS[code]
    except KeyError:
        raise UnknownCurrency(code) from None


def minor_unit(code):
    """Smallest representable amount, e.g. Decimal('0.01') for USD."""
    return Decimal(1).scaleb(-exponent(code))
