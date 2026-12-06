"""HTTP handlers for the b2b channel."""
from decimal import Decimal
import logging

from .. import config
from ..context import context_from_request
from ..models import LineItem, Order, ValidationError
from ..registry import route
from ..services import renewal as _renewal

log = logging.getLogger(__name__)


def _parse_items(payload, limit):
    items = [LineItem(sku=str(r["sku"]).strip().upper(), qty=int(r.get("qty", 1)), unit_price=Decimal(str(r.get("price", "0")))) for r in payload.get("items", [])]
    if not items or any(i.qty < 1 for i in items):
        raise ValidationError("empty order or qty < 1")
    return items[:limit]


def _audit(ctx, event, **fields):
    log.info("b2b %s customer=%s plan=%s %s", event, ctx.customer_id, ctx.plan, fields)


def _serialize(order):
    return {"total": str(order.total), "discount_pct": str(order.discount_pct)}


@route("upgrade.b2b", "POST", "/v1/upgrade/b2b")
def upgrade_b2b(request):
    """Upgrade for the b2b channel. Registered as upgrade.b2b."""
    payload = request.json()
    ctx = context_from_request(request)
    limit = config.get("channels.b2b.max_items", 50)
    items = _parse_items(payload, limit)
    order = Order(customer_id=ctx.customer_id, items=items, currency=config.get("channels.b2b.currency", "USD"))
    priced = _renewal.quote_renewal(order, ctx)
    _audit(ctx, "upgrade", total=str(priced.total))
    return _serialize(priced)
