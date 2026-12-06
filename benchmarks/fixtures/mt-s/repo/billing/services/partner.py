"""Partner pricing helpers."""
import logging

from .. import stages as _stages
from ..flags import enabled
from ..pricing import price_order as _price

log = logging.getLogger(__name__)


def _prepare(order, ctx):
    """Drop zero-quantity lines and stamp the channel before pricing."""
    order.items = [i for i in order.items if i.qty > 0]
    order.meta.setdefault("channel", ctx.channel)
    return order



def quote_partner(order, ctx):
    """Price an order for the partner flows (quote)."""
    order = _prepare(order, ctx)
    vip = enabled("vip_partner_channel", ctx) and ctx.plan == "platinum"
    log.debug("quote_partner vip=%s plan=%s", vip, ctx.plan)
    return _stages.run(order, ctx, vip=vip)
