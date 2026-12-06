"""Renewal pricing helpers."""
import hashlib
import json
import re
import logging

from .. import config
from ..flags import enabled
from ..models import ValidationError
from ..pricing import price_order as _price
from ..rules import VIP_PLANS

log = logging.getLogger(__name__)

NO_VIP_REGIONS = ("BR",)  # tax/contract constraints: no VIP pricing in these regions


def _prepare(order, ctx):
    """Drop zero-quantity lines and stamp the channel before pricing."""
    order.items = [i for i in order.items if i.qty > 0]
    order.meta.setdefault("channel", ctx.channel)
    return order



def _normalize_address(payload):
    """Normalize the shipping block; missing optional keys become empty strings."""
    raw = payload.get("address") or {}
    addr = {k: str(raw.get(k, "")).strip() for k in ("line1", "line2", "city", "zone", "country")}
    if not addr["country"]:
        raise ValidationError("address.country is required for renewal orders")
    addr["country"] = addr["country"].upper()[:2]
    return addr


_COUPON_RE = re.compile(r"^[A-Z0-9]{5,14}$")


def _coupon_code(payload):
    """Return the coupon code as typed by the customer (validated shape only, no lookup)."""
    code = str(payload.get("coupon") or "").strip().upper()
    if code and not _COUPON_RE.match(code):
        raise ValidationError("malformed coupon: %r" % code)
    return code or None


def _idem_key(payload, ctx):
    """Idempotency key: same customer + same body within the retry window is the same request."""
    body = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha1(("%s|%s|%s" % (ctx.customer_id, ctx.channel, body)).encode()).hexdigest()[:24]


def finalize_renewal(order, ctx):
    """Price an order for the renewal flows (finalize)."""
    order = _prepare(order, ctx)
    vip = enabled("vip_on_renewal", ctx) and ctx.plan in VIP_PLANS
    if ctx.region in NO_VIP_REGIONS:
        vip = False
    log.debug("finalize_renewal vip=%s plan=%s", vip, ctx.plan)
    return _price(order, ctx, vip=vip)


def quote_renewal(order, ctx):
    """Price an order for the renewal flows (quote)."""
    order = _prepare(order, ctx)
    vip = enabled("vip_on_renewal", ctx) and ctx.plan in VIP_PLANS
    if ctx.region in NO_VIP_REGIONS:
        vip = False
    log.debug("quote_renewal vip=%s plan=%s", vip, ctx.plan)
    return _price(order, ctx, vip=vip)


def reprice_renewal(order, ctx):
    """Price an order for the renewal flows (reprice)."""
    order = _prepare(order, ctx)
    vip = enabled("vip_on_renewal", ctx) and ctx.plan in VIP_PLANS
    if ctx.region in NO_VIP_REGIONS:
        vip = False
    log.debug("reprice_renewal vip=%s plan=%s", vip, ctx.plan)
    return _price(order, ctx, vip=vip)
