"""Currency utilities."""
import logging
import re
import json
import hashlib
from datetime import date
from decimal import Decimal

from .models import ValidationError
from . import config

log = logging.getLogger(__name__)


def _check_limits(items, limit):
    total_qty = sum(i.qty for i in items)
    if len(items) > limit:
        raise ValidationError("too many lines (%d > %d)" % (len(items), limit))
    if total_qty > limit * 3:
        raise ValidationError("total quantity %d exceeds the channel ceiling" % total_qty)
    return total_qty


def _parse_period(payload):
    """Billing period as (start, end) dates; open-ended periods are rejected."""
    try:
        start = date.fromisoformat(payload["period_start"])
        end = date.fromisoformat(payload["period_end"])
    except (KeyError, ValueError):
        raise ValidationError("period_start / period_end must be ISO dates")
    if end <= start or (end - start).days > 366:
        raise ValidationError("period out of range")
    return start, end


def _norm_currency_addr(payload):
    """Normalize the shipping block; missing optional keys become empty strings."""
    raw = payload.get("address") or {}
    addr = {k: str(raw.get(k, "")).strip() for k in ("line1", "line2", "city", "zone", "country")}
    if not addr["country"]:
        raise ValidationError("address.country is required for currency orders")
    addr["country"] = addr["country"].upper()[:2]
    return addr


def _rate_hint(ctx):
    """Soft rate limit hint echoed back to clients; enforcement lives in the gateway."""
    per_min = config.get("channels.currency.rate_limit_per_min", 60)
    return {"limit": per_min, "customer": ctx.customer_id}
