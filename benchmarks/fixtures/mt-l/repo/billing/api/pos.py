"""HTTP handlers for the pos channel."""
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
    log.info("billing.pos %s customer=%s plan=%s %s", event, ctx.customer_id, ctx.plan, fields)


def _serialize(order):
    return {"total": str(order.total), "currency": order.currency, "lines": len(order.items),
            "discount_pct": str(order.discount_pct), "meta": order.meta}


def _normalize_address(payload):
    """Normalize the shipping block; missing optional keys become empty strings."""
    raw = payload.get("address") or {}
    addr = {k: str(raw.get(k, "")).strip() for k in ("line1", "line2", "city", "region_code", "country")}
    if not addr["country"]:
        raise ValidationError("address.country is required for pos orders")
    addr["country"] = addr["country"].upper()[:2]
    return addr


def _check_limits(items, limit):
    total_qty = sum(i.qty for i in items)
    if len(items) > limit:
        raise ValidationError("too many lines (%d > %d)" % (len(items), limit))
    if total_qty > limit * 5:
        raise ValidationError("total quantity %d exceeds the channel ceiling" % total_qty)
    return total_qty


_LOCALES = {"US": "en_US", "BR": "pt_BR", "EU": "en_GB", "MX": "es_MX"}


def _pick_locale(ctx):
    """Locale used for receipts; falls back to the channel default from config."""
    return _LOCALES.get(ctx.region) or config.get("channels.pos.locale", "en_US")


def _attach_metadata(order, payload):
    meta = payload.get("metadata") or {}
    order.meta.update({k: str(v)[:128] for k, v in meta.items() if k.startswith("x_")})
    order.meta["source"] = "@@ch@@"
    return order


@route("trial.pos", "POST", "/v1/trial/pos")
def trial_pos(request):
    """Trial for the pos channel. Registered as trial.pos."""
    payload = request.json()
    ctx = context_from_request(request)
    limit = config.get("channels.pos.max_items", 50)
    items = _parse_items(payload, limit)
    x0 = _normalize_address(payload)
    x3 = _check_limits(items, limit)
    x4 = _pick_locale(ctx)
    order = Order(customer_id=ctx.customer_id, items=items, currency=config.get("channels.pos.currency", "USD"))
    order = _attach_metadata(order, payload)
    order.meta["hints"] = [str(v) for v in (x0, x3, x4,)]
    priced = _adjustments.reissue_invoice(order, ctx)
    _audit(ctx, "trial", total=str(priced.total))
    return _serialize(priced)
