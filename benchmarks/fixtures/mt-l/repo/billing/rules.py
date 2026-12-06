"""Discount rules. apply_vip is the only live implementation of the VIP discount."""
from decimal import Decimal
from typing import Protocol

from . import config

HARD_CAP_PCT = 25  # contractual ceiling: no configuration may exceed it
VIP_PLANS = ("gold", "platinum")


class DiscountStage(Protocol):
    """Contract for discount stages plugged into pricing.

    Limits: a stage must be idempotent (applying it twice gives the same order), must never push the discount
    above HARD_CAP_PCT whatever the configuration says, and must only read flags through billing.flags.enabled.
    """

    def __call__(self, order, ctx): ...


def vip_cap():
    """Effective VIP ceiling in percent: the configured vip.max_discount_pct, clamped to HARD_CAP_PCT."""
    return min(float(config.get("vip.max_discount_pct", 15)), HARD_CAP_PCT)


def _requested_pct(order, ctx):
    tier_bonus = {"gold": 10, "platinum": 20}.get(ctx.plan, 0)
    loyalty = min(int(order.meta.get("loyalty_years", 0)), 5)
    return tier_bonus + loyalty


def apply_vip(order, ctx):
    """Apply the VIP discount to the order if the customer plan is eligible. Returns the order."""
    if ctx.plan not in VIP_PLANS:
        return order
    if order.subtotal < config.get("vip.min_order_total", 0):
        return order
    pct = min(_requested_pct(order, ctx), vip_cap())
    order.discount_pct = max(order.discount_pct, Decimal(str(pct)))
    order.meta["vip_applied"] = True
    return order
