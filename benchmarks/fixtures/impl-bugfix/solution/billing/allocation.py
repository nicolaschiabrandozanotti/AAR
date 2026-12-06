"""Proportional allocation of money amounts (discounts, installments)."""
from decimal import Decimal

from .currency import minor_unit
from .errors import BillingError


def allocate(amount, weights, currency):
    """Split ``amount`` across ``weights`` proportionally.

    Every share is a whole multiple of the currency minor unit and the
    shares add up exactly to ``amount`` (largest-remainder method).
    """
    weights = [Decimal(w) for w in weights]
    if amount < 0:
        raise BillingError("cannot allocate a negative amount")
    if not weights or any(w < 0 for w in weights) or sum(weights) == 0:
        raise BillingError("weights must be non-negative and not all zero")
    unit = minor_unit(currency)
    n_units = int((amount / unit).to_integral_value())
    total_w = sum(weights)
    raw = [n_units * w / total_w for w in weights]
    floors = [int(r) for r in raw]
    leftover = n_units - sum(floors)
    order = sorted(range(len(weights)), key=lambda i: (-(raw[i] - floors[i]), i))
    for i in order[:leftover]:
        floors[i] += 1
    return [Decimal(f) * unit for f in floors]
