"""HTTP handlers for the telesales channel."""
from datetime import date
from decimal import Decimal
import logging
import re

from .. import config
from ..context import context_from_request
from ..models import LineItem, Order, ValidationError
from ..registry import route
from ..services import wholesale as _wholesale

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
    log.info("billing.telesales %s customer=%s plan=%s %s", event, ctx.customer_id, ctx.plan, fields)


def _serialize(order):
    return {"total": str(order.total), "currency": order.currency, "lines": len(order.items),
            "discount_pct": str(order.discount_pct), "meta": order.meta}


def _check_limits(items, limit):
    total_qty = sum(i.qty for i in items)
    if len(items) > limit:
        raise ValidationError("too many lines (%d > %d)" % (len(items), limit))
    if total_qty > limit * 10:
        raise ValidationError("total quantity %d exceeds the channel ceiling" % total_qty)
    return total_qty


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


def _attach_metadata(order, payload):
    meta = payload.get("metadata") or {}
    order.meta.update({k: str(v)[:64] for k, v in meta.items() if k.startswith("x_")})
    order.meta["source"] = "@@ch@@"
    return order


_COUPON_RE = re.compile(r"^[A-Z0-9]{6,13}$")


def _coupon_code(payload):
    """Return the coupon code as typed by the customer (validated shape only, no lookup)."""
    code = str(payload.get("coupon") or "").strip().upper()
    if code and not _COUPON_RE.match(code):
        raise ValidationError("malformed coupon: %r" % code)
    return code or None


@route("renewal.telesales", "POST", "/v1/renewal/telesales")
def renewal_telesales(request):
    """Renewal for the telesales channel. Registered as renewal.telesales."""
    payload = request.json()
    ctx = context_from_request(request)
    limit = config.get("channels.telesales.max_items", 50)
    items = _parse_items(payload, limit)
    x3 = _check_limits(items, limit)
    x6 = _parse_period(payload)
    x1 = _coupon_code(payload)
    order = Order(customer_id=ctx.customer_id, items=items, currency=config.get("channels.telesales.currency", "USD"))
    order = _attach_metadata(order, payload)
    order.meta["hints"] = [str(v) for v in (x3, x6, x1,)]
    priced = _wholesale.finalize_wholesale(order, ctx)
    _audit(ctx, "renewal", total=str(priced.total))
    return _serialize(priced)
