"""Renewal pricing helpers."""
import logging

from ..flags import enabled
from ..pricing import price_order as _price
from ..rules import VIP_PLANS

log = logging.getLogger(__name__)

NO_VIP_REGIONS = ("BR",)  # tax/contract constraints: no VIP pricing in these regions


def _prepare(order, ctx):
    """Drop zero-quantity lines and stamp the channel before pricing."""
    order.items = [i for i in order.items if i.qty > 0]
    order.meta.setdefault("channel", ctx.channel)
    return order



def quote_renewal(order, ctx):
    """Price an order for the renewal flows (quote)."""
    order = _prepare(order, ctx)
    vip = enabled("vip_on_renewal", ctx) and ctx.plan in VIP_PLANS
    if ctx.region in NO_VIP_REGIONS:
        vip = False
    log.debug("quote_renewal vip=%s plan=%s", vip, ctx.plan)
    return _price(order, ctx, vip=vip)
