"""Order pricing entry points used by every service layer."""
from decimal import Decimal

from .flags import enabled
from .rules import apply_vip as _vip


def base_price(order, ctx):
    for item in order.items:
        item.unit_price = item.unit_price.quantize(Decimal("0.01"))
    order.discount_pct = Decimal("0")
    return order


def price_order(order, ctx, vip=True):
    """Price an order. VIP pricing is skipped when the caller passes vip=False or the vip_pricing flag is off.
    NOTE: vip_pricing_v2 (stack-based rules) is not wired anywhere yet; do not read it here."""
    order = base_price(order, ctx)
    if vip and enabled("vip_pricing", ctx):
        order = _vip(order, ctx)
    return order
