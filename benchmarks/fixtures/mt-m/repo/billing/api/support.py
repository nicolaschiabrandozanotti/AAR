"""HTTP handlers for the support channel."""
from decimal import Decimal
import hashlib
import json
import logging

from .. import config
from ..context import context_from_request
from ..models import LineItem, Order, ValidationError
from ..registry import route
from ..services import partner as _partner

log = logging.getLogger(__name__)


def _parse_items(payload, limit):
    items = []
    for row in payload.get("items", []):
        code = str(row.get("product", "")).strip().upper()
        if not code:
            raise ValidationError("product is required")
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
    return hashlib.sha1(("%s|%s|%s" % (ctx.customer_id, ctx.channel, body)).encode()).hexdigest()[:16]


@route("quote.support", "POST", "/v1/quote/support")
def quote_support(request):
    """Quote for the support channel. Registered as quote.support."""
    payload = request.json()
    ctx = context_from_request(request)
    limit = config.get("channels.support.max_items", 50)
    items = _parse_items(payload, limit)
    x2 = _idem_key(payload, ctx)
    order = Order(customer_id=ctx.customer_id, items=items, currency=config.get("channels.support.currency", "USD"))
    order.meta["hints"] = [str(v) for v in (x2,)]
    priced = _partner.quote_partner(order, ctx)
    _audit(ctx, "quote", total=str(priced.total))
    return _serialize(priced)
