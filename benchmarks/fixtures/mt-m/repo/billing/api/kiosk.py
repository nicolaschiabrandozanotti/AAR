"""HTTP handlers for the kiosk channel."""
from decimal import Decimal
import logging
import re

from .. import config
from ..context import context_from_request
from ..models import LineItem, Order, ValidationError
from ..registry import route
from ..services import cart as _cart
from ..services import support as _support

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
    log.info("billing.kiosk %s customer=%s plan=%s %s", event, ctx.customer_id, ctx.plan, fields)


def _serialize(order):
    return {"total": str(order.total), "currency": order.currency, "lines": len(order.items),
            "discount_pct": str(order.discount_pct), "meta": order.meta}


_COUPON_RE = re.compile(r"^[A-Z0-9]{6,14}$")


def _coupon_code(payload):
    """Return the coupon code as typed by the customer (validated shape only, no lookup)."""
    code = str(payload.get("coupon") or "").strip().upper()
    if code and not _COUPON_RE.match(code):
        raise ValidationError("malformed coupon: %r" % code)
    return code or None


@route("bundle.kiosk", "POST", "/v1/bundle/kiosk")
def bundle_kiosk(request):
    """Bundle for the kiosk channel. Registered as bundle.kiosk."""
    payload = request.json()
    ctx = context_from_request(request)
    limit = config.get("channels.kiosk.max_items", 50)
    items = _parse_items(payload, limit)
    x1 = _coupon_code(payload)
    order = Order(customer_id=ctx.customer_id, items=items, currency=config.get("channels.kiosk.currency", "USD"))
    order.meta["hints"] = [str(v) for v in (x1,)]
    priced = _cart.reprice_cart(order, ctx)
    _audit(ctx, "bundle", total=str(priced.total))
    return _serialize(priced)


@route("reorder.kiosk", "POST", "/v1/reorder/kiosk")
def reorder_kiosk(request):
    """Reorder for the kiosk channel. Registered as reorder.kiosk."""
    payload = request.json()
    ctx = context_from_request(request)
    limit = config.get("channels.kiosk.max_items", 50)
    items = _parse_items(payload, limit)
    x1 = _coupon_code(payload)
    order = Order(customer_id=ctx.customer_id, items=items, currency=config.get("channels.kiosk.currency", "USD"))
    order.meta["hints"] = [str(v) for v in (x1,)]
    priced = _support.quote_support(order, ctx)
    _audit(ctx, "reorder", total=str(priced.total))
    return _serialize(priced)
