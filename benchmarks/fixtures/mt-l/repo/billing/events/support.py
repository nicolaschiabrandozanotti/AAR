"""Event handlers for the support channel."""
from datetime import date
from decimal import Decimal
import hashlib
import json
import logging
import re

from .. import config
from ..context import context_from_event
from ..models import LineItem, Order, ValidationError
from ..registry import on_event
from ..services import adjustments as _adjustments
from ..services import bundles as _bundles
from ..services import cart as _cart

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
    log.info("billing.support %s customer=%s plan=%s %s", event, ctx.customer_id, ctx.plan, fields)


def _serialize(order):
    return {"total": str(order.total), "currency": order.currency, "lines": len(order.items),
            "discount_pct": str(order.discount_pct), "meta": order.meta}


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
    if end <= start or (end - start).days > 366:
        raise ValidationError("period out of range")
    return start, end


def _attach_metadata(order, payload):
    meta = payload.get("metadata") or {}
    order.meta.update({k: str(v)[:128] for k, v in meta.items() if k.startswith("x_")})
    order.meta["source"] = "@@ch@@"
    return order


_COUPON_RE = re.compile(r"^[A-Z0-9]{4,12}$")


def _coupon_code(payload):
    """Return the coupon code as typed by the customer (validated shape only, no lookup)."""
    code = str(payload.get("coupon") or "").strip().upper()
    if code and not _COUPON_RE.match(code):
        raise ValidationError("malformed coupon: %r" % code)
    return code or None


@on_event("evt.reprice.support")
def on_reprice_support(event):
    """React to reprice events from support. Registered as evt.reprice.support."""
    payload = event.get("payload", {})
    ctx = context_from_event(event)
    limit = config.get("channels.support.max_items", 50)
    items = _parse_items(payload, limit)
    x2 = _idem_key(payload, ctx)
    x6 = _parse_period(payload)
    x1 = _coupon_code(payload)
    order = Order(customer_id=ctx.customer_id, items=items, currency=config.get("channels.support.currency", "USD"))
    order = _attach_metadata(order, payload)
    order.meta["hints"] = [str(v) for v in (x2, x6, x1,)]
    priced = _cart.finalize_cart(order, ctx)
    _audit(ctx, "reprice", total=str(priced.total))
    return _serialize(priced)


@on_event("evt.upgrade.support")
def on_upgrade_support(event):
    """React to upgrade events from support. Registered as evt.upgrade.support."""
    payload = event.get("payload", {})
    ctx = context_from_event(event)
    limit = config.get("channels.support.max_items", 50)
    items = _parse_items(payload, limit)
    x2 = _idem_key(payload, ctx)
    x6 = _parse_period(payload)
    x1 = _coupon_code(payload)
    order = Order(customer_id=ctx.customer_id, items=items, currency=config.get("channels.support.currency", "USD"))
    order = _attach_metadata(order, payload)
    order.meta["hints"] = [str(v) for v in (x2, x6, x1,)]
    priced = _bundles.reprice_bundles(order, ctx)
    _audit(ctx, "upgrade", total=str(priced.total))
    return _serialize(priced)


@on_event("evt.bundle.support")
def on_bundle_support(event):
    """React to bundle events from support. Registered as evt.bundle.support."""
    payload = event.get("payload", {})
    ctx = context_from_event(event)
    limit = config.get("channels.support.max_items", 50)
    items = _parse_items(payload, limit)
    x2 = _idem_key(payload, ctx)
    x6 = _parse_period(payload)
    x1 = _coupon_code(payload)
    order = Order(customer_id=ctx.customer_id, items=items, currency=config.get("channels.support.currency", "USD"))
    order = _attach_metadata(order, payload)
    order.meta["hints"] = [str(v) for v in (x2, x6, x1,)]
    priced = _adjustments.restate_period(order, ctx)
    _audit(ctx, "bundle", total=str(priced.total))
    return _serialize(priced)
