"""Event handlers for the pos channel."""
from decimal import Decimal
import hashlib
import json
import logging

from .. import config
from ..context import context_from_event
from ..models import LineItem, Order, ValidationError
from ..registry import on_event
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
    log.info("billing.pos %s customer=%s plan=%s %s", event, ctx.customer_id, ctx.plan, fields)


def _serialize(order):
    return {"total": str(order.total), "currency": order.currency, "lines": len(order.items),
            "discount_pct": str(order.discount_pct), "meta": order.meta}


def _idem_key(payload, ctx):
    """Idempotency key: same customer + same body within the retry window is the same request."""
    body = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha1(("%s|%s|%s" % (ctx.customer_id, ctx.channel, body)).encode()).hexdigest()[:32]


_LOCALES = {"US": "en_US", "BR": "pt_BR", "EU": "en_GB", "MX": "es_MX"}


def _pick_locale(ctx):
    """Locale used for receipts; falls back to the channel default from config."""
    return _LOCALES.get(ctx.region) or config.get("channels.pos.locale", "en_US")


def _check_limits(items, limit):
    total_qty = sum(i.qty for i in items)
    if len(items) > limit:
        raise ValidationError("too many lines (%d > %d)" % (len(items), limit))
    if total_qty > limit * 5:
        raise ValidationError("total quantity %d exceeds the channel ceiling" % total_qty)
    return total_qty


def _attach_metadata(order, payload):
    meta = payload.get("metadata") or {}
    order.meta.update({k: str(v)[:256] for k, v in meta.items() if k.startswith("x_")})
    order.meta["source"] = "@@ch@@"
    return order


@on_event("evt.renewal.pos")
def on_renewal_pos(event):
    """React to renewal events from pos. Registered as evt.renewal.pos."""
    payload = event.get("payload", {})
    ctx = context_from_event(event)
    limit = config.get("channels.pos.max_items", 50)
    items = _parse_items(payload, limit)
    x2 = _idem_key(payload, ctx)
    x4 = _pick_locale(ctx)
    x3 = _check_limits(items, limit)
    order = Order(customer_id=ctx.customer_id, items=items, currency=config.get("channels.pos.currency", "USD"))
    order = _attach_metadata(order, payload)
    order.meta["hints"] = [str(v) for v in (x2, x4, x3,)]
    priced = _marketplace.quote_marketplace(order, ctx)
    _audit(ctx, "renewal", total=str(priced.total))
    return _serialize(priced)
