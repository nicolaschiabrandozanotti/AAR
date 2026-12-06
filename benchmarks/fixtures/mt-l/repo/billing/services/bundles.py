"""Bundles pricing helpers."""
import hashlib
import json
import re
import logging

from .. import config
from .. import stages as _stages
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
    addr = {k: str(raw.get(k, "")).strip() for k in ("line1", "line2", "city", "zone", "country")}
    if not addr["country"]:
        raise ValidationError("address.country is required for bundles orders")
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


def finalize_bundles(order, ctx):
    """Price an order for the bundles flows (finalize)."""
    order = _prepare(order, ctx)
    vip = enabled("vip_bundle_pricing", ctx) and ctx.plan in VIP_PLANS
    log.debug("finalize_bundles vip=%s plan=%s", vip, ctx.plan)
    return _stages.run(order, ctx, vip=vip)


def quote_bundles(order, ctx):
    """Price an order for the bundles flows (quote)."""
    order = _prepare(order, ctx)
    vip = enabled("vip_bundle_pricing", ctx) and ctx.plan in VIP_PLANS
    log.debug("quote_bundles vip=%s plan=%s", vip, ctx.plan)
    return _stages.run(order, ctx, vip=vip)


def reprice_bundles(order, ctx):
    """Price an order for the bundles flows (reprice)."""
    order = _prepare(order, ctx)
    vip = enabled("vip_bundle_pricing", ctx) and ctx.plan in VIP_PLANS
    log.debug("reprice_bundles vip=%s plan=%s", vip, ctx.plan)
    return _stages.run(order, ctx, vip=vip)
