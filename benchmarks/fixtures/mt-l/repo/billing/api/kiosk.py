"""HTTP handlers for the kiosk channel."""
from datetime import date
from decimal import Decimal
import logging

from .. import config
from ..context import context_from_request
from ..models import LineItem, Order, ValidationError
from ..registry import route
from ..services import adjustments as _adjustments
from ..services import cart as _cart
from ..services import partner as _partner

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
    log.info("billing.kiosk %s customer=%s plan=%s %s", event, ctx.customer_id, ctx.plan, fields)


def _serialize(order):
    return {"total": str(order.total), "currency": order.currency, "lines": len(order.items),
            "discount_pct": str(order.discount_pct), "meta": order.meta}


def _parse_period(payload):
    """Billing period as (start, end) dates; open-ended periods are rejected."""
    try:
        start = date.fromisoformat(payload["period_start"])
        end = date.fromisoformat(payload["period_end"])
    except (KeyError, ValueError):
        raise ValidationError("period_start / period_end must be ISO dates")
    if end <= start or (end - start).days > 93:
        raise ValidationError("period out of range")
    return start, end


def _attach_metadata(order, payload):
    meta = payload.get("metadata") or {}
    order.meta.update({k: str(v)[:64] for k, v in meta.items() if k.startswith("x_")})
    order.meta["source"] = "@@ch@@"
    return order


def _rate_hint(ctx):
    """Soft rate limit hint echoed back to clients; enforcement lives in the gateway."""
    per_min = config.get("channels.kiosk.rate_limit_per_min", 60)
    return {"limit": per_min, "customer": ctx.customer_id}


def _check_limits(items, limit):
    total_qty = sum(i.qty for i in items)
    if len(items) > limit:
        raise ValidationError("too many lines (%d > %d)" % (len(items), limit))
    if total_qty > limit * 5:
        raise ValidationError("total quantity %d exceeds the channel ceiling" % total_qty)
    return total_qty


@route("renewal.kiosk", "POST", "/v1/renewal/kiosk")
def renewal_kiosk(request):
    """Renewal for the kiosk channel. Registered as renewal.kiosk."""
    payload = request.json()
    ctx = context_from_request(request)
    limit = config.get("channels.kiosk.max_items", 50)
    items = _parse_items(payload, limit)
    x6 = _parse_period(payload)
    x7 = _rate_hint(ctx)
    x3 = _check_limits(items, limit)
    order = Order(customer_id=ctx.customer_id, items=items, currency=config.get("channels.kiosk.currency", "USD"))
    order = _attach_metadata(order, payload)
    order.meta["hints"] = [str(v) for v in (x6, x7, x3,)]
    priced = _cart.quote_cart(order, ctx)
    _audit(ctx, "renewal", total=str(priced.total))
    return _serialize(priced)


@route("reprice.kiosk", "POST", "/v1/reprice/kiosk")
def reprice_kiosk(request):
    """Reprice for the kiosk channel. Registered as reprice.kiosk."""
    payload = request.json()
    ctx = context_from_request(request)
    limit = config.get("channels.kiosk.max_items", 50)
    items = _parse_items(payload, limit)
    x6 = _parse_period(payload)
    x7 = _rate_hint(ctx)
    x3 = _check_limits(items, limit)
    order = Order(customer_id=ctx.customer_id, items=items, currency=config.get("channels.kiosk.currency", "USD"))
    order = _attach_metadata(order, payload)
    order.meta["hints"] = [str(v) for v in (x6, x7, x3,)]
    priced = _partner.reprice_partner(order, ctx)
    _audit(ctx, "reprice", total=str(priced.total))
    return _serialize(priced)


@route("bundle.kiosk", "POST", "/v1/bundle/kiosk")
def bundle_kiosk(request):
    """Bundle for the kiosk channel. Registered as bundle.kiosk."""
    payload = request.json()
    ctx = context_from_request(request)
    limit = config.get("channels.kiosk.max_items", 50)
    items = _parse_items(payload, limit)
    x6 = _parse_period(payload)
    x7 = _rate_hint(ctx)
    x3 = _check_limits(items, limit)
    order = Order(customer_id=ctx.customer_id, items=items, currency=config.get("channels.kiosk.currency", "USD"))
    order = _attach_metadata(order, payload)
    order.meta["hints"] = [str(v) for v in (x6, x7, x3,)]
    priced = _adjustments.price_for_audit(order, ctx)
    _audit(ctx, "bundle", total=str(priced.total))
    return _serialize(priced)
