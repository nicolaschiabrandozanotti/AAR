"""HTTP handlers for the reseller channel."""
from datetime import date
from decimal import Decimal
import logging
import re

from .. import config
from ..context import context_from_request
from ..models import LineItem, Order, ValidationError
from ..registry import route
from ..services import cart as _cart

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
    log.info("billing.reseller %s customer=%s plan=%s %s", event, ctx.customer_id, ctx.plan, fields)


def _serialize(order):
    return {"total": str(order.total), "currency": order.currency, "lines": len(order.items),
            "discount_pct": str(order.discount_pct), "meta": order.meta}


def _normalize_address(payload):
    """Normalize the shipping block; missing optional keys become empty strings."""
    raw = payload.get("address") or {}
    addr = {k: str(raw.get(k, "")).strip() for k in ("line1", "line2", "city", "shipping_zone", "country")}
    if not addr["country"]:
        raise ValidationError("address.country is required for reseller orders")
    addr["country"] = addr["country"].upper()[:2]
    return addr


def _parse_period(payload):
    """Billing period as (start, end) dates; open-ended periods are rejected."""
    try:
        start = date.fromisoformat(payload["period_start"])
        end = date.fromisoformat(payload["period_end"])
    except (KeyError, ValueError):
        raise ValidationError("period_start / period_end must be ISO dates")
    if end <= start or (end - start).days > 366:
        raise ValidationError("period out of range")
    return start, end


def _rate_hint(ctx):
    """Soft rate limit hint echoed back to clients; enforcement lives in the gateway."""
    per_min = config.get("channels.reseller.rate_limit_per_min", 240)
    return {"limit": per_min, "customer": ctx.customer_id}


_COUPON_RE = re.compile(r"^[A-Z0-9]{4,11}$")


def _coupon_code(payload):
    """Return the coupon code as typed by the customer (validated shape only, no lookup)."""
    code = str(payload.get("coupon") or "").strip().upper()
    if code and not _COUPON_RE.match(code):
        raise ValidationError("malformed coupon: %r" % code)
    return code or None


@route("quote.reseller", "POST", "/v1/quote/reseller")
def quote_reseller(request):
    """Quote for the reseller channel. Registered as quote.reseller."""
    payload = request.json()
    ctx = context_from_request(request)
    limit = config.get("channels.reseller.max_items", 50)
    items = _parse_items(payload, limit)
    x0 = _normalize_address(payload)
    x6 = _parse_period(payload)
    x7 = _rate_hint(ctx)
    x1 = _coupon_code(payload)
    order = Order(customer_id=ctx.customer_id, items=items, currency=config.get("channels.reseller.currency", "USD"))
    order.meta["hints"] = [str(v) for v in (x0, x6, x7, x1,)]
    priced = _cart.reprice_cart(order, ctx)
    _audit(ctx, "quote", total=str(priced.total))
    return _serialize(priced)
