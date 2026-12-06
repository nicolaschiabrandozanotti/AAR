"""HTTP handlers for the kiosk channel."""
from decimal import Decimal
import logging

from .. import config
from .. import pricing as _pricing
from ..context import context_from_request
from ..models import LineItem, Order, ValidationError
from ..registry import route

log = logging.getLogger(__name__)


def _parse_items(payload, limit):
    items = [LineItem(sku=str(r["item_code"]).strip().upper(), qty=int(r.get("qty", 1)), unit_price=Decimal(str(r.get("price", "0")))) for r in payload.get("items", [])]
    if not items or any(i.qty < 1 for i in items):
        raise ValidationError("empty order or qty < 1")
    return items[:limit]


def _audit(ctx, event, **fields):
    log.info("kiosk %s customer=%s plan=%s %s", event, ctx.customer_id, ctx.plan, fields)


def _serialize(order):
    return {"total": str(order.total), "discount_pct": str(order.discount_pct)}


@route("renewal.kiosk", "POST", "/v1/renewal/kiosk")
def renewal_kiosk(request):
    """Renewal for the kiosk channel. Registered as renewal.kiosk."""
    payload = request.json()
    ctx = context_from_request(request)
    limit = config.get("channels.kiosk.max_items", 50)
    items = _parse_items(payload, limit)
    order = Order(customer_id=ctx.customer_id, items=items, currency=config.get("channels.kiosk.currency", "USD"))
    priced = _pricing.price_order(order, ctx)
    _audit(ctx, "renewal", total=str(priced.total))
    return _serialize(priced)
