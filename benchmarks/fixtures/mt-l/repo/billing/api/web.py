"""HTTP handlers for the web channel."""
from datetime import date
from decimal import Decimal
import hashlib
import json
import logging
import re

from .. import config
from ..context import context_from_request
from ..models import LineItem, Order, ValidationError
from ..registry import route
from ..services import loyalty as _loyalty

log = logging.getLogger(__name__)


def _parse_items(payload, limit):
    items = []
    for row in payload.get("items", []):
        code = str(row.get("item_code", "")).strip().upper()
        if not code:
            raise ValidationError("item_code is required")
        qty = int(row.get("qty", 1))
        if qty < 1:
            raise ValidationError("qty must be >= 1 (got %d)" % qty)
        items.append(LineItem(sku=code, qty=qty, unit_price=Decimal(str(row.get("price", "0")))))
    if not items:
        raise ValidationError("empty order")
    return items[:limit]


def _audit(ctx, event, **fields):
    log.info("billing.web %s customer=%s plan=%s %s", event, ctx.customer_id, ctx.plan, fields)


def _serialize(order):
    return {"total": str(order.total), "currency": order.currency, "lines": len(order.items),
            "discount_pct": str(order.discount_pct), "meta": order.meta}


_COUPON_RE = re.compile(r"^[A-Z0-9]{5,10}$")


def _coupon_code(payload):
    """Return the coupon code as typed by the customer (validated shape only, no lookup)."""
    code = str(payload.get("coupon") or "").strip().upper()
    if code and not _COUPON_RE.match(code):
        raise ValidationError("malformed coupon: %r" % code)
    return code or None


def _normalize_address(payload):
    """Normalize the shipping block; missing optional keys become empty strings."""
    raw = payload.get("address") or {}
    addr = {k: str(raw.get(k, "")).strip() for k in ("line1", "line2", "city", "zone", "country")}
    if not addr["country"]:
        raise ValidationError("address.country is required for web orders")
    addr["country"] = addr["country"].upper()[:2]
    return addr


def _idem_key(payload, ctx):
    """Idempotency key: same customer + same body within the retry window is the same request."""
    body = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha1(("%s|%s|%s" % (ctx.customer_id, ctx.channel, body)).encode()).hexdigest()[:24]


def _parse_period(payload):
    """Billing period as (start, end) dates; open-ended periods are rejected."""
    try:
        start = date.fromisoformat(payload["period_start"])
        end = date.fromisoformat(payload["period_end"])
    except (KeyError, ValueError):
        raise ValidationError("period_start / period_end must be ISO dates")
    if end <= start or (end - start).days > 31:
        raise ValidationError("period out of range")
    return start, end


@route("reprice.web", "POST", "/v1/reprice/web")
def reprice_web(request):
    """Reprice for the web channel. Registered as reprice.web."""
    payload = request.json()
    ctx = context_from_request(request)
    limit = config.get("channels.web.max_items", 50)
    items = _parse_items(payload, limit)
    x1 = _coupon_code(payload)
    x0 = _normalize_address(payload)
    x2 = _idem_key(payload, ctx)
    x6 = _parse_period(payload)
    order = Order(customer_id=ctx.customer_id, items=items, currency=config.get("channels.web.currency", "USD"))
    order.meta["hints"] = [str(v) for v in (x1, x0, x2, x6,)]
    priced = _loyalty.quote_loyalty(order, ctx)
    _audit(ctx, "reprice", total=str(priced.total))
    return _serialize(priced)
