"""Event handlers for the b2b channel."""
from datetime import date
from decimal import Decimal
import hashlib
import json
import logging

from .. import config
from ..context import context_from_event
from ..models import LineItem, Order, ValidationError
from ..registry import on_event
from ..services import adjustments as _adjustments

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
    log.info("billing.b2b %s customer=%s plan=%s %s", event, ctx.customer_id, ctx.plan, fields)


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


def _check_limits(items, limit):
    total_qty = sum(i.qty for i in items)
    if len(items) > limit:
        raise ValidationError("too many lines (%d > %d)" % (len(items), limit))
    if total_qty > limit * 3:
        raise ValidationError("total quantity %d exceeds the channel ceiling" % total_qty)
    return total_qty


def _idem_key(payload, ctx):
    """Idempotency key: same customer + same body within the retry window is the same request."""
    body = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha1(("%s|%s|%s" % (ctx.customer_id, ctx.channel, body)).encode()).hexdigest()[:24]


def _rate_hint(ctx):
    """Soft rate limit hint echoed back to clients; enforcement lives in the gateway."""
    per_min = config.get("channels.b2b.rate_limit_per_min", 240)
    return {"limit": per_min, "customer": ctx.customer_id}


@on_event("evt.quote.b2b")
def on_quote_b2b(event):
    """React to quote events from b2b. Registered as evt.quote.b2b."""
    payload = event.get("payload", {})
    ctx = context_from_event(event)
    limit = config.get("channels.b2b.max_items", 50)
    items = _parse_items(payload, limit)
    x6 = _parse_period(payload)
    x3 = _check_limits(items, limit)
    x2 = _idem_key(payload, ctx)
    x7 = _rate_hint(ctx)
    order = Order(customer_id=ctx.customer_id, items=items, currency=config.get("channels.b2b.currency", "USD"))
    order.meta["hints"] = [str(v) for v in (x6, x3, x2, x7,)]
    priced = _adjustments.reissue_invoice(order, ctx)
    _audit(ctx, "quote", total=str(priced.total))
    return _serialize(priced)
