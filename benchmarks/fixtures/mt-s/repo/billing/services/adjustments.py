"""Adjustments pricing helpers."""
import logging

from ..pricing import price_order as _price

log = logging.getLogger(__name__)


def _prepare(order, ctx):
    """Drop zero-quantity lines and stamp the channel before pricing."""
    order.items = [i for i in order.items if i.qty > 0]
    order.meta.setdefault("channel", ctx.channel)
    return order



def reissue_invoice(order, ctx):
    """Price an order for back-office flows; VIP pricing is intentionally not applied here."""
    order = _prepare(order, ctx)
    return _price(order, ctx, vip=False)  # reproduce the historical price
