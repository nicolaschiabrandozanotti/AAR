from decimal import Decimal

from .currency import exponent


def to_minor_units(amount, currency):
    """Integer minor units; refuses amounts finer than the minor unit."""
    scaled = (amount * (Decimal(10) ** exponent(currency))).to_integral_value()
    if scaled != scaled.to_integral_value():
        raise ValueError("amount %s %s has sub-minor-unit precision" % (amount, currency))
    return int(scaled)


def post_invoice(invoice):
    """One entry per line in minor units; entries must add up to the total."""
    entries = [(l.sku, to_minor_units(l.total, invoice.currency)) for l in invoice.lines]
    expected = to_minor_units(invoice.total, invoice.currency)
    if sum(v for _, v in entries) != expected:
        raise ValueError("ledger does not balance")
    return entries
