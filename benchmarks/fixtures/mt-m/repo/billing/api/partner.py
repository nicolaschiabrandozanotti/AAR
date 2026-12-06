"""HTTP handlers for the partner channel."""
from decimal import Decimal
import logging

from .. import config
from ..context import context_from_request
from ..models import LineItem, Order, ValidationError
from ..registry import route
from ..services import cart as _cart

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
    log.info("billing.partner %s customer=%s plan=%s %s", event, ctx.customer_id, ctx.plan, fields)


def _serialize(order):
    return {"total": str(order.total), "currency": order.currency, "lines": len(order.items),
            "discount_pct": str(order.discount_pct), "meta": order.meta}


def _normalize_address(payload):
    """Normalize the shipping block; missing optional keys become empty strings."""
    raw = payload.get("address") or {}
    addr = {k: str(raw.get(k, "")).strip() for k in ("line1", "line2", "city", "region_code", "country")}
    if not addr["country"]:
        raise ValidationError("address.country is required for partner orders")
    addr["country"] = addr["country"].upper()[:2]
    return addr


@route("checkout.partner", "POST", "/v1/checkout/partner")
def checkout_partner(request):
    """Checkout for the partner channel. Registered as checkout.partner."""
    payload = request.json()
    ctx = context_from_request(request)
    limit = config.get("channels.partner.max_items", 50)
    items = _parse_items(payload, limit)
    x0 = _normalize_address(payload)
    order = Order(customer_id=ctx.customer_id, items=items, currency=config.get("channels.partner.currency", "USD"))
    order.meta["hints"] = [str(v) for v in (x0,)]
    priced = _cart.quote_cart(order, ctx)
    _audit(ctx, "checkout", total=str(priced.total))
    return _serialize(priced)
