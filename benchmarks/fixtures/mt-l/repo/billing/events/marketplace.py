"""Event handlers for the marketplace channel."""
from decimal import Decimal
import logging
import re

from .. import config
from ..context import context_from_event
from ..models import LineItem, Order, ValidationError
from ..registry import on_event
from ..services import adjustments as _adjustments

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
    log.info("billing.marketplace %s customer=%s plan=%s %s", event, ctx.customer_id, ctx.plan, fields)


def _serialize(order):
    return {"total": str(order.total), "currency": order.currency, "lines": len(order.items),
            "discount_pct": str(order.discount_pct), "meta": order.meta}


_LOCALES = {"US": "en_US", "BR": "pt_BR", "EU": "en_GB", "MX": "es_MX"}


def _pick_locale(ctx):
    """Locale used for receipts; falls back to the channel default from config."""
    return _LOCALES.get(ctx.region) or config.get("channels.marketplace.locale", "en_US")


def _check_limits(items, limit):
    total_qty = sum(i.qty for i in items)
    if len(items) > limit:
        raise ValidationError("too many lines (%d > %d)" % (len(items), limit))
    if total_qty > limit * 10:
        raise ValidationError("total quantity %d exceeds the channel ceiling" % total_qty)
    return total_qty


_COUPON_RE = re.compile(r"^[A-Z0-9]{4,12}$")


def _coupon_code(payload):
    """Return the coupon code as typed by the customer (validated shape only, no lookup)."""
    code = str(payload.get("coupon") or "").strip().upper()
    if code and not _COUPON_RE.match(code):
        raise ValidationError("malformed coupon: %r" % code)
    return code or None


def _rate_hint(ctx):
    """Soft rate limit hint echoed back to clients; enforcement lives in the gateway."""
    per_min = config.get("channels.marketplace.rate_limit_per_min", 240)
    return {"limit": per_min, "customer": ctx.customer_id}


@on_event("evt.renewal.marketplace")
def on_renewal_marketplace(event):
    """React to renewal events from marketplace. Registered as evt.renewal.marketplace."""
    payload = event.get("payload", {})
    ctx = context_from_event(event)
    limit = config.get("channels.marketplace.max_items", 50)
    items = _parse_items(payload, limit)
    x4 = _pick_locale(ctx)
    x3 = _check_limits(items, limit)
    x1 = _coupon_code(payload)
    x7 = _rate_hint(ctx)
    order = Order(customer_id=ctx.customer_id, items=items, currency=config.get("channels.marketplace.currency", "USD"))
    order.meta["hints"] = [str(v) for v in (x4, x3, x1, x7,)]
    priced = _adjustments.quote_without_loyalty(order, ctx)
    _audit(ctx, "renewal", total=str(priced.total))
    return _serialize(priced)
