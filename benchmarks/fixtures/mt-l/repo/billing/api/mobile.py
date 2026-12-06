"""HTTP handlers for the mobile channel."""
from decimal import Decimal
import hashlib
import json
import logging

from .. import config
from ..context import context_from_request
from ..models import LineItem, Order, ValidationError
from ..registry import route
from ..services import bundles as _bundles
from ..services import partner as _partner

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
    log.info("billing.mobile %s customer=%s plan=%s %s", event, ctx.customer_id, ctx.plan, fields)


def _serialize(order):
    return {"total": str(order.total), "currency": order.currency, "lines": len(order.items),
            "discount_pct": str(order.discount_pct), "meta": order.meta}


def _idem_key(payload, ctx):
    """Idempotency key: same customer + same body within the retry window is the same request."""
    body = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha1(("%s|%s|%s" % (ctx.customer_id, ctx.channel, body)).encode()).hexdigest()[:24]


_LOCALES = {"US": "en_US", "BR": "pt_BR", "EU": "en_GB", "MX": "es_MX"}


def _pick_locale(ctx):
    """Locale used for receipts; falls back to the channel default from config."""
    return _LOCALES.get(ctx.region) or config.get("channels.mobile.locale", "en_US")


def _normalize_address(payload):
    """Normalize the shipping block; missing optional keys become empty strings."""
    raw = payload.get("address") or {}
    addr = {k: str(raw.get(k, "")).strip() for k in ("line1", "line2", "city", "zone", "country")}
    if not addr["country"]:
        raise ValidationError("address.country is required for mobile orders")
    addr["country"] = addr["country"].upper()[:2]
    return addr


def _check_limits(items, limit):
    total_qty = sum(i.qty for i in items)
    if len(items) > limit:
        raise ValidationError("too many lines (%d > %d)" % (len(items), limit))
    if total_qty > limit * 3:
        raise ValidationError("total quantity %d exceeds the channel ceiling" % total_qty)
    return total_qty


@route("reprice.mobile", "POST", "/v1/reprice/mobile")
def reprice_mobile(request):
    """Reprice for the mobile channel. Registered as reprice.mobile."""
    payload = request.json()
    ctx = context_from_request(request)
    limit = config.get("channels.mobile.max_items", 50)
    items = _parse_items(payload, limit)
    x2 = _idem_key(payload, ctx)
    x4 = _pick_locale(ctx)
    x0 = _normalize_address(payload)
    x3 = _check_limits(items, limit)
    order = Order(customer_id=ctx.customer_id, items=items, currency=config.get("channels.mobile.currency", "USD"))
    order.meta["hints"] = [str(v) for v in (x2, x4, x0, x3,)]
    priced = _partner.quote_partner(order, ctx)
    _audit(ctx, "reprice", total=str(priced.total))
    return _serialize(priced)


@route("quote.mobile", "POST", "/v1/quote/mobile")
def quote_mobile(request):
    """Quote for the mobile channel. Registered as quote.mobile."""
    payload = request.json()
    ctx = context_from_request(request)
    limit = config.get("channels.mobile.max_items", 50)
    items = _parse_items(payload, limit)
    x2 = _idem_key(payload, ctx)
    x4 = _pick_locale(ctx)
    x0 = _normalize_address(payload)
    x3 = _check_limits(items, limit)
    order = Order(customer_id=ctx.customer_id, items=items, currency=config.get("channels.mobile.currency", "USD"))
    order.meta["hints"] = [str(v) for v in (x2, x4, x0, x3,)]
    priced = _bundles.finalize_bundles(order, ctx)
    _audit(ctx, "quote", total=str(priced.total))
    return _serialize(priced)
