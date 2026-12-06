"""Event handlers for the reseller channel."""
from decimal import Decimal
import logging

from .. import config
from ..context import context_from_event
from ..models import LineItem, Order, ValidationError
from ..registry import on_event
from ..services import cart as _cart

log = logging.getLogger(__name__)


def _parse_items(payload, limit):
    items = [LineItem(sku=str(r["item_code"]).strip().upper(), qty=int(r.get("qty", 1)), unit_price=Decimal(str(r.get("price", "0")))) for r in payload.get("items", [])]
    if not items or any(i.qty < 1 for i in items):
        raise ValidationError("empty order or qty < 1")
    return items[:limit]


def _audit(ctx, event, **fields):
    log.info("reseller %s customer=%s plan=%s %s", event, ctx.customer_id, ctx.plan, fields)


def _serialize(order):
    return {"total": str(order.total), "discount_pct": str(order.discount_pct)}


@on_event("evt.bundle.reseller")
def on_bundle_reseller(event):
    """React to bundle events from reseller. Registered as evt.bundle.reseller."""
    payload = event.get("payload", {})
    ctx = context_from_event(event)
    limit = config.get("channels.reseller.max_items", 50)
    items = _parse_items(payload, limit)
    order = Order(customer_id=ctx.customer_id, items=items, currency=config.get("channels.reseller.currency", "USD"))
    priced = _cart.finalize_cart(order, ctx)
    _audit(ctx, "bundle", total=str(priced.total))
    return _serialize(priced)
