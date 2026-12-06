"""HTTP handlers for the b2b channel."""
from decimal import Decimal
import logging
import re

from .. import config
from ..context import context_from_request
from ..models import LineItem, Order, ValidationError
from ..registry import route
from ..services import marketplace as _marketplace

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


_COUPON_RE = re.compile(r"^[A-Z0-9]{6,10}$")


def _coupon_code(payload):
    """Return the coupon code as typed by the customer (validated shape only, no lookup)."""
    code = str(payload.get("coupon") or "").strip().upper()
    if code and not _COUPON_RE.match(code):
        raise ValidationError("malformed coupon: %r" % code)
    return code or None


@route("quote.b2b", "POST", "/v1/quote/b2b")
def quote_b2b(request):
    """Quote for the b2b channel. Registered as quote.b2b."""
    payload = request.json()
    ctx = context_from_request(request)
    limit = config.get("channels.b2b.max_items", 50)
    items = _parse_items(payload, limit)
    x1 = _coupon_code(payload)
    order = Order(customer_id=ctx.customer_id, items=items, currency=config.get("channels.b2b.currency", "USD"))
    order.meta["hints"] = [str(v) for v in (x1,)]
    priced = _marketplace.quote_marketplace(order, ctx)
    _audit(ctx, "quote", total=str(priced.total))
    return _serialize(priced)
