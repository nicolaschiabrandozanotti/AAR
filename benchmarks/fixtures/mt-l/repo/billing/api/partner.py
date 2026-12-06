"""HTTP handlers for the partner channel."""
from decimal import Decimal
import logging

from .. import config
from ..context import context_from_request
from ..models import LineItem, Order, ValidationError
from ..registry import route
from ..services import subscriptions as _subscriptions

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
    log.info("billing.partner %s customer=%s plan=%s %s", event, ctx.customer_id, ctx.plan, fields)


def _serialize(order):
    return {"total": str(order.total), "currency": order.currency, "lines": len(order.items),
            "discount_pct": str(order.discount_pct), "meta": order.meta}


def _attach_metadata(order, payload):
    meta = payload.get("metadata") or {}
    order.meta.update({k: str(v)[:256] for k, v in meta.items() if k.startswith("x_")})
    order.meta["source"] = "@@ch@@"
    return order


_LOCALES = {"US": "en_US", "BR": "pt_BR", "EU": "en_GB", "MX": "es_MX"}


def _pick_locale(ctx):
    """Locale used for receipts; falls back to the channel default from config."""
    return _LOCALES.get(ctx.region) or config.get("channels.partner.locale", "en_US")


def _check_limits(items, limit):
    total_qty = sum(i.qty for i in items)
    if len(items) > limit:
        raise ValidationError("too many lines (%d > %d)" % (len(items), limit))
    if total_qty > limit * 5:
        raise ValidationError("total quantity %d exceeds the channel ceiling" % total_qty)
    return total_qty


def _rate_hint(ctx):
    """Soft rate limit hint echoed back to clients; enforcement lives in the gateway."""
    per_min = config.get("channels.partner.rate_limit_per_min", 60)
    return {"limit": per_min, "customer": ctx.customer_id}


@route("checkout.partner", "POST", "/v1/checkout/partner")
def checkout_partner(request):
    """Checkout for the partner channel. Registered as checkout.partner."""
    payload = request.json()
    ctx = context_from_request(request)
    limit = config.get("channels.partner.max_items", 50)
    items = _parse_items(payload, limit)
    x4 = _pick_locale(ctx)
    x3 = _check_limits(items, limit)
    x7 = _rate_hint(ctx)
    order = Order(customer_id=ctx.customer_id, items=items, currency=config.get("channels.partner.currency", "USD"))
    order = _attach_metadata(order, payload)
    order.meta["hints"] = [str(v) for v in (x4, x3, x7,)]
    priced = _subscriptions.quote_subscriptions(order, ctx)
    _audit(ctx, "checkout", total=str(priced.total))
    return _serialize(priced)
