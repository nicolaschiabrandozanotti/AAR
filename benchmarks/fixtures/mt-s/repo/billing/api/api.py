"""HTTP handlers for the api channel."""
from decimal import Decimal
import logging

from .. import config
from ..context import context_from_request
from ..models import LineItem, Order, ValidationError
from ..registry import route
from ..services import adjustments as _adjustments

log = logging.getLogger(__name__)


def _parse_items(payload, limit):
    items = [LineItem(sku=str(r["product"]).strip().upper(), qty=int(r.get("qty", 1)), unit_price=Decimal(str(r.get("price", "0")))) for r in payload.get("items", [])]
    if not items or any(i.qty < 1 for i in items):
        raise ValidationError("empty order or qty < 1")
    return items[:limit]


def _audit(ctx, event, **fields):
    log.info("api %s customer=%s plan=%s %s", event, ctx.customer_id, ctx.plan, fields)


def _serialize(order):
    return {"total": str(order.total), "discount_pct": str(order.discount_pct)}


@route("quote.api", "POST", "/v1/quote/api")
def quote_api(request):
    """Quote for the api channel. Registered as quote.api."""
    payload = request.json()
    ctx = context_from_request(request)
    limit = config.get("channels.api.max_items", 50)
    items = _parse_items(payload, limit)
    order = Order(customer_id=ctx.customer_id, items=items, currency=config.get("channels.api.currency", "USD"))
    priced = _adjustments.reissue_invoice(order, ctx)
    _audit(ctx, "quote", total=str(priced.total))
    return _serialize(priced)
