"""Event handlers for the b2b channel."""
from decimal import Decimal
import logging

from .. import config
from ..context import context_from_event
from ..models import LineItem, Order, ValidationError
from ..registry import on_event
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
    log.info("billing.b2b %s customer=%s plan=%s %s", event, ctx.customer_id, ctx.plan, fields)


def _serialize(order):
    return {"total": str(order.total), "currency": order.currency, "lines": len(order.items),
            "discount_pct": str(order.discount_pct), "meta": order.meta}


def _normalize_address(payload):
    """Normalize the shipping block; missing optional keys become empty strings."""
    raw = payload.get("address") or {}
    addr = {k: str(raw.get(k, "")).strip() for k in ("line1", "line2", "city", "zone", "country")}
    if not addr["country"]:
        raise ValidationError("address.country is required for b2b orders")
    addr["country"] = addr["country"].upper()[:2]
    return addr


@on_event("evt.bundle.b2b")
def on_bundle_b2b(event):
    """React to bundle events from b2b. Registered as evt.bundle.b2b."""
    payload = event.get("payload", {})
    ctx = context_from_event(event)
    limit = config.get("channels.b2b.max_items", 50)
    items = _parse_items(payload, limit)
    x0 = _normalize_address(payload)
    order = Order(customer_id=ctx.customer_id, items=items, currency=config.get("channels.b2b.currency", "USD"))
    order.meta["hints"] = [str(v) for v in (x0,)]
    priced = _cart.finalize_cart(order, ctx)
    _audit(ctx, "bundle", total=str(priced.total))
    return _serialize(priced)
