"""Cart pricing helpers."""
import logging

from ..flags import enabled
from ..pricing import price_order as _price
from ..rules import VIP_PLANS

log = logging.getLogger(__name__)


def _prepare(order, ctx):
    """Drop zero-quantity lines and stamp the channel before pricing."""
    order.items = [i for i in order.items if i.qty > 0]
    order.meta.setdefault("channel", ctx.channel)
    return order



def finalize_cart(order, ctx):
    """Price an order for the cart flows (finalize)."""
    order = _prepare(order, ctx)
    vip = enabled("vip_on_cart", ctx) and ctx.plan in VIP_PLANS
    log.debug("finalize_cart vip=%s plan=%s", vip, ctx.plan)
    return _price(order, ctx, vip=vip)


def quote_cart(order, ctx):
    """Price an order for the cart flows (quote)."""
    order = _prepare(order, ctx)
    vip = enabled("vip_on_cart", ctx) and ctx.plan in VIP_PLANS
    log.debug("quote_cart vip=%s plan=%s", vip, ctx.plan)
    return _price(order, ctx, vip=vip)
