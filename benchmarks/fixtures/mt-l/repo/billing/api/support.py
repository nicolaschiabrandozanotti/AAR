"""HTTP handlers for the support channel."""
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
from ..services import subscriptions as _subscriptions

log = logging.getLogger(__name__)


def _parse_items(payload, limit):
    items = []
    for row in payload.get("items", []):
        code = str(row.get("sku", "")).strip().upper()
        if not code:
            raise ValidationError("sku is required")
        qty = int(row.get("qty", 1))
        if qty < 1:
            raise ValidationError("qty must be >= 1 (got %d)" % qty)
        items.append(LineItem(sku=code, qty=qty, unit_price=Decimal(str(row.get("price", "0")))))
    if not items:
        raise ValidationError("empty order")
    return items[:limit]


def _audit(ctx, event, **fields):
    log.info("billing.support %s customer=%s plan=%s %s", event, ctx.customer_id, ctx.plan, fields)


def _serialize(order):
    return {"total": str(order.total), "currency": order.currency, "lines": len(order.items),
            "discount_pct": str(order.discount_pct), "meta": order.meta}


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


def _idem_key(payload, ctx):
    """Idempotency key: same customer + same body within the retry window is the same request."""
    body = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha1(("%s|%s|%s" % (ctx.customer_id, ctx.channel, body)).encode()).hexdigest()[:16]


_COUPON_RE = re.compile(r"^[A-Z0-9]{6,14}$")


def _coupon_code(payload):
    """Return the coupon code as typed by the customer (validated shape only, no lookup)."""
    code = str(payload.get("coupon") or "").strip().upper()
    if code and not _COUPON_RE.match(code):
        raise ValidationError("malformed coupon: %r" % code)
    return code or None


def _check_limits(items, limit):
    total_qty = sum(i.qty for i in items)
    if len(items) > limit:
        raise ValidationError("too many lines (%d > %d)" % (len(items), limit))
    if total_qty > limit * 10:
        raise ValidationError("total quantity %d exceeds the channel ceiling" % total_qty)
    return total_qty


@route("renewal.support", "POST", "/v1/renewal/support")
def renewal_support(request):
    """Renewal for the support channel. Registered as renewal.support."""
    payload = request.json()
    ctx = context_from_request(request)
    limit = config.get("channels.support.max_items", 50)
    items = _parse_items(payload, limit)
    x6 = _parse_period(payload)
    x2 = _idem_key(payload, ctx)
    x1 = _coupon_code(payload)
    x3 = _check_limits(items, limit)
    order = Order(customer_id=ctx.customer_id, items=items, currency=config.get("channels.support.currency", "USD"))
    order.meta["hints"] = [str(v) for v in (x6, x2, x1, x3,)]
    priced = _subscriptions.reprice_subscriptions(order, ctx)
    _audit(ctx, "renewal", total=str(priced.total))
    return _serialize(priced)
