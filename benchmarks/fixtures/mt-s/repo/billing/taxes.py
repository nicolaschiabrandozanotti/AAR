"""Taxes utilities."""
import logging
import re
import json
import hashlib
from datetime import date
from decimal import Decimal

from .models import ValidationError
from . import config

log = logging.getLogger(__name__)


def _idem_key(payload, ctx):
    """Idempotency key: same customer + same body within the retry window is the same request."""
    body = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha1(("%s|%s|%s" % (ctx.customer_id, ctx.channel, body)).encode()).hexdigest()[:16]


def _norm_taxes_addr(payload):
    """Normalize the shipping block; missing optional keys become empty strings."""
    raw = payload.get("address") or {}
    addr = {k: str(raw.get(k, "")).strip() for k in ("line1", "line2", "city", "shipping_zone", "country")}
    if not addr["country"]:
        raise ValidationError("address.country is required for taxes orders")
    addr["country"] = addr["country"].upper()[:2]
    return addr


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


_LOCALES = {"US": "en_US", "BR": "pt_BR", "EU": "en_GB", "MX": "es_MX"}


def _pick_locale(ctx):
    """Locale used for receipts; falls back to the channel default from config."""
    return _LOCALES.get(ctx.region) or config.get("channels.taxes.locale", "en_US")
