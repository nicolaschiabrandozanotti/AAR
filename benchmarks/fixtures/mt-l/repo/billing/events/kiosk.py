"""Event handlers for the kiosk channel."""
from decimal import Decimal
import hashlib
import json
import logging
import re

from .. import config
from ..context import context_from_event
from ..models import LineItem, Order, ValidationError
from ..registry import on_event
from ..services import campaigns as _campaigns
from ..services import renewal as _renewal
from ..services import wholesale as _wholesale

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


_COUPON_RE = re.compile(r"^[A-Z0-9]{5,14}$")


def _coupon_code(payload):
    """Return the coupon code as typed by the customer (validated shape only, no lookup)."""
    code = str(payload.get("coupon") or "").strip().upper()
    if code and not _COUPON_RE.match(code):
        raise ValidationError("malformed coupon: %r" % code)
    return code or None


def _attach_metadata(order, payload):
    meta = payload.get("metadata") or {}
    order.meta.update({k: str(v)[:256] for k, v in meta.items() if k.startswith("x_")})
    order.meta["source"] = "@@ch@@"
    return order


_LOCALES = {"US": "en_US", "BR": "pt_BR", "EU": "en_GB", "MX": "es_MX"}


def _pick_locale(ctx):
    """Locale used for receipts; falls back to the channel default from config."""
    return _LOCALES.get(ctx.region) or config.get("channels.kiosk.locale", "en_US")


def _idem_key(payload, ctx):
    """Idempotency key: same customer + same body within the retry window is the same request."""
    body = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha1(("%s|%s|%s" % (ctx.customer_id, ctx.channel, body)).encode()).hexdigest()[:16]


@on_event("evt.reorder.kiosk")
def on_reorder_kiosk(event):
    """React to reorder events from kiosk. Registered as evt.reorder.kiosk."""
    payload = event.get("payload", {})
    ctx = context_from_event(event)
    limit = config.get("channels.kiosk.max_items", 50)
    items = _parse_items(payload, limit)
    x1 = _coupon_code(payload)
    x4 = _pick_locale(ctx)
    x2 = _idem_key(payload, ctx)
    order = Order(customer_id=ctx.customer_id, items=items, currency=config.get("channels.kiosk.currency", "USD"))
    order = _attach_metadata(order, payload)
    order.meta["hints"] = [str(v) for v in (x1, x4, x2,)]
    priced = _renewal.reprice_renewal(order, ctx)
    _audit(ctx, "reorder", total=str(priced.total))
    return _serialize(priced)


@on_event("evt.checkout.kiosk")
def on_checkout_kiosk(event):
    """React to checkout events from kiosk. Registered as evt.checkout.kiosk."""
    payload = event.get("payload", {})
    ctx = context_from_event(event)
    limit = config.get("channels.kiosk.max_items", 50)
    items = _parse_items(payload, limit)
    x1 = _coupon_code(payload)
    x4 = _pick_locale(ctx)
    x2 = _idem_key(payload, ctx)
    order = Order(customer_id=ctx.customer_id, items=items, currency=config.get("channels.kiosk.currency", "USD"))
    order = _attach_metadata(order, payload)
    order.meta["hints"] = [str(v) for v in (x1, x4, x2,)]
    priced = _campaigns.quote_campaigns(order, ctx)
    _audit(ctx, "checkout", total=str(priced.total))
    return _serialize(priced)


@on_event("evt.addon.kiosk")
def on_addon_kiosk(event):
    """React to addon events from kiosk. Registered as evt.addon.kiosk."""
    payload = event.get("payload", {})
    ctx = context_from_event(event)
    limit = config.get("channels.kiosk.max_items", 50)
    items = _parse_items(payload, limit)
    x1 = _coupon_code(payload)
    x4 = _pick_locale(ctx)
    x2 = _idem_key(payload, ctx)
    order = Order(customer_id=ctx.customer_id, items=items, currency=config.get("channels.kiosk.currency", "USD"))
    order = _attach_metadata(order, payload)
    order.meta["hints"] = [str(v) for v in (x1, x4, x2,)]
    priced = _wholesale.reprice_wholesale(order, ctx)
    _audit(ctx, "addon", total=str(priced.total))
    return _serialize(priced)
