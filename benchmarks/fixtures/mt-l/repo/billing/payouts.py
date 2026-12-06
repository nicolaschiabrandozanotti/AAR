"""Payouts utilities."""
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
    return hashlib.sha1(("%s|%s|%s" % (ctx.customer_id, ctx.channel, body)).encode()).hexdigest()[:24]


def _rate_hint(ctx):
    """Soft rate limit hint echoed back to clients; enforcement lives in the gateway."""
    per_min = config.get("channels.payouts.rate_limit_per_min", 60)
    return {"limit": per_min, "customer": ctx.customer_id}


_LOCALES = {"US": "en_US", "BR": "pt_BR", "EU": "en_GB", "MX": "es_MX"}


def _pick_locale(ctx):
    """Locale used for receipts; falls back to the channel default from config."""
    return _LOCALES.get(ctx.region) or config.get("channels.payouts.locale", "en_US")


def _attach_metadata(order, payload):
    meta = payload.get("metadata") or {}
    order.meta.update({k: str(v)[:256] for k, v in meta.items() if k.startswith("x_")})
    order.meta["source"] = "@@ch@@"
    return order
