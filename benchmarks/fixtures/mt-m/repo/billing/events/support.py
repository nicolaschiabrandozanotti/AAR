"""Event handlers for the support channel."""
from decimal import Decimal
import logging

from .. import config
from ..context import context_from_event
from ..models import LineItem, Order, ValidationError
from ..registry import on_event
from ..services import renewal as _renewal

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


def _check_limits(items, limit):
    total_qty = sum(i.qty for i in items)
    if len(items) > limit:
        raise ValidationError("too many lines (%d > %d)" % (len(items), limit))
    if total_qty > limit * 10:
        raise ValidationError("total quantity %d exceeds the channel ceiling" % total_qty)
    return total_qty


@on_event("evt.addon.support")
def on_addon_support(event):
    """React to addon events from support. Registered as evt.addon.support."""
    payload = event.get("payload", {})
    ctx = context_from_event(event)
    limit = config.get("channels.support.max_items", 50)
    items = _parse_items(payload, limit)
    x3 = _check_limits(items, limit)
    order = Order(customer_id=ctx.customer_id, items=items, currency=config.get("channels.support.currency", "USD"))
    order.meta["hints"] = [str(v) for v in (x3,)]
    priced = _renewal.reprice_renewal(order, ctx)
    _audit(ctx, "addon", total=str(priced.total))
    return _serialize(priced)
