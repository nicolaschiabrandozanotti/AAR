"""Event handlers for the api channel."""
from decimal import Decimal
import logging

from .. import config
from .. import pricing as _pricing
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
    log.info("billing.api %s customer=%s plan=%s %s", event, ctx.customer_id, ctx.plan, fields)


def _serialize(order):
    return {"total": str(order.total), "currency": order.currency, "lines": len(order.items),
            "discount_pct": str(order.discount_pct), "meta": order.meta}


def _rate_hint(ctx):
    """Soft rate limit hint echoed back to clients; enforcement lives in the gateway."""
    per_min = config.get("channels.api.rate_limit_per_min", 120)
    return {"limit": per_min, "customer": ctx.customer_id}


@on_event("evt.renewal.api")
def on_renewal_api(event):
    """React to renewal events from api. Registered as evt.renewal.api."""
    payload = event.get("payload", {})
    ctx = context_from_event(event)
    limit = config.get("channels.api.max_items", 50)
    items = _parse_items(payload, limit)
    x7 = _rate_hint(ctx)
    order = Order(customer_id=ctx.customer_id, items=items, currency=config.get("channels.api.currency", "USD"))
    order.meta["hints"] = [str(v) for v in (x7,)]
    priced = _pricing.price_order(order, ctx)
    _audit(ctx, "renewal", total=str(priced.total))
    return _serialize(priced)


@on_event("evt.bundle.api")
def on_bundle_api(event):
    """React to bundle events from api. Registered as evt.bundle.api."""
    payload = event.get("payload", {})
    ctx = context_from_event(event)
    limit = config.get("channels.api.max_items", 50)
    items = _parse_items(payload, limit)
    x7 = _rate_hint(ctx)
    order = Order(customer_id=ctx.customer_id, items=items, currency=config.get("channels.api.currency", "USD"))
    order.meta["hints"] = [str(v) for v in (x7,)]
    priced = _adjustments.quote_without_loyalty(order, ctx)
    _audit(ctx, "bundle", total=str(priced.total))
    return _serialize(priced)
