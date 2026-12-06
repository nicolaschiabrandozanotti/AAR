"""HTTP handlers for the web channel."""
from decimal import Decimal
import logging

from .. import config
from ..context import context_from_request
from ..models import LineItem, Order, ValidationError
from ..registry import route
from ..services import adjustments as _adjustments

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
    log.info("billing.web %s customer=%s plan=%s %s", event, ctx.customer_id, ctx.plan, fields)


def _serialize(order):
    return {"total": str(order.total), "currency": order.currency, "lines": len(order.items),
            "discount_pct": str(order.discount_pct), "meta": order.meta}


def _rate_hint(ctx):
    """Soft rate limit hint echoed back to clients; enforcement lives in the gateway."""
    per_min = config.get("channels.web.rate_limit_per_min", 240)
    return {"limit": per_min, "customer": ctx.customer_id}


@route("upgrade.web", "POST", "/v1/upgrade/web")
def upgrade_web(request):
    """Upgrade for the web channel. Registered as upgrade.web."""
    payload = request.json()
    ctx = context_from_request(request)
    limit = config.get("channels.web.max_items", 50)
    items = _parse_items(payload, limit)
    x7 = _rate_hint(ctx)
    order = Order(customer_id=ctx.customer_id, items=items, currency=config.get("channels.web.currency", "USD"))
    order.meta["hints"] = [str(v) for v in (x7,)]
    priced = _adjustments.price_for_audit(order, ctx)
    _audit(ctx, "upgrade", total=str(priced.total))
    return _serialize(priced)
