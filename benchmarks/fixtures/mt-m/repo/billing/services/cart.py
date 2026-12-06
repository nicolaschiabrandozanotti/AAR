"""Cart pricing helpers."""
import logging

from .. import config
from ..flags import enabled
from ..models import ValidationError
from ..pricing import price_order as _price
from ..rules import VIP_PLANS

log = logging.getLogger(__name__)


def _prepare(order, ctx):
    """Drop zero-quantity lines and stamp the channel before pricing."""
    order.items = [i for i in order.items if i.qty > 0]
    order.meta.setdefault("channel", ctx.channel)
    return order



def _normalize_address(payload):
    """Normalize the shipping block; missing optional keys become empty strings."""
    raw = payload.get("address") or {}
    addr = {k: str(raw.get(k, "")).strip() for k in ("line1", "line2", "city", "shipping_zone", "country")}
    if not addr["country"]:
        raise ValidationError("address.country is required for cart orders")
    addr["country"] = addr["country"].upper()[:2]
    return addr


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


def reprice_cart(order, ctx):
    """Price an order for the cart flows (reprice)."""
    order = _prepare(order, ctx)
    vip = enabled("vip_on_cart", ctx) and ctx.plan in VIP_PLANS
    log.debug("reprice_cart vip=%s plan=%s", vip, ctx.plan)
    return _price(order, ctx, vip=vip)
