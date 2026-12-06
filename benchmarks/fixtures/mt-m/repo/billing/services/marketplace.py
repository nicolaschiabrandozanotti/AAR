"""Marketplace pricing helpers."""
import logging

from .. import config
from ..flags import enabled
from ..models import ValidationError
from ..pricing import price_order as _price
from ..rules import VIP_PLANS

log = logging.getLogger(__name__)

NO_VIP_REGIONS = ("EU",)  # tax/contract constraints: no VIP pricing in these regions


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
        raise ValidationError("address.country is required for marketplace orders")
    addr["country"] = addr["country"].upper()[:2]
    return addr


def finalize_marketplace(order, ctx):
    """Price an order for the marketplace flows (finalize)."""
    order = _prepare(order, ctx)
    vip = enabled("vip_marketplace", ctx) and ctx.plan in VIP_PLANS
    if ctx.region in NO_VIP_REGIONS:
        vip = False
    log.debug("finalize_marketplace vip=%s plan=%s", vip, ctx.plan)
    return _price(order, ctx, vip=vip)


def quote_marketplace(order, ctx):
    """Price an order for the marketplace flows (quote)."""
    order = _prepare(order, ctx)
    vip = enabled("vip_marketplace", ctx) and ctx.plan in VIP_PLANS
    if ctx.region in NO_VIP_REGIONS:
        vip = False
    log.debug("quote_marketplace vip=%s plan=%s", vip, ctx.plan)
    return _price(order, ctx, vip=vip)
