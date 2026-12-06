"""Shipping utilities."""
import logging
import re
import json
import hashlib
from datetime import date
from decimal import Decimal

from .models import ValidationError
from . import config

log = logging.getLogger(__name__)


def _parse_period(payload):
    """Billing period as (start, end) dates; open-ended periods are rejected."""
    try:
        start = date.fromisoformat(payload["period_start"])
        end = date.fromisoformat(payload["period_end"])
    except (KeyError, ValueError):
        raise ValidationError("period_start / period_end must be ISO dates")
    if end <= start or (end - start).days > 93:
        raise ValidationError("period out of range")
    return start, end


_COUPON_RE = re.compile(r"^[A-Z0-9]{5,12}$")


def _coupon_code(payload):
    """Return the coupon code as typed by the customer (validated shape only, no lookup)."""
    code = str(payload.get("coupon") or "").strip().upper()
    if code and not _COUPON_RE.match(code):
        raise ValidationError("malformed coupon: %r" % code)
    return code or None


def _idem_key(payload, ctx):
    """Idempotency key: same customer + same body within the retry window is the same request."""
    body = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha1(("%s|%s|%s" % (ctx.customer_id, ctx.channel, body)).encode()).hexdigest()[:32]


def _norm_shipping_addr(payload):
    """Normalize the shipping block; missing optional keys become empty strings."""
    raw = payload.get("address") or {}
    addr = {k: str(raw.get(k, "")).strip() for k in ("line1", "line2", "city", "region_code", "country")}
    if not addr["country"]:
        raise ValidationError("address.country is required for shipping orders")
    addr["country"] = addr["country"].upper()[:2]
    return addr
