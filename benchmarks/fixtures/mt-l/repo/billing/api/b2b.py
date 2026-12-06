"""HTTP handlers for the b2b channel."""
from decimal import Decimal
import hashlib
import json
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
    log.info("billing.b2b %s customer=%s plan=%s %s", event, ctx.customer_id, ctx.plan, fields)


def _serialize(order):
    return {"total": str(order.total), "currency": order.currency, "lines": len(order.items),
            "discount_pct": str(order.discount_pct), "meta": order.meta}


_LOCALES = {"US": "en_US", "BR": "pt_BR", "EU": "en_GB", "MX": "es_MX"}


def _pick_locale(ctx):
    """Locale used for receipts; falls back to the channel default from config."""
    return _LOCALES.get(ctx.region) or config.get("channels.b2b.locale", "en_US")


def _normalize_address(payload):
    """Normalize the shipping block; missing optional keys become empty strings."""
    raw = payload.get("address") or {}
    addr = {k: str(raw.get(k, "")).strip() for k in ("line1", "line2", "city", "region_code", "country")}
    if not addr["country"]:
        raise ValidationError("address.country is required for b2b orders")
    addr["country"] = addr["country"].upper()[:2]
    return addr


def _rate_hint(ctx):
    """Soft rate limit hint echoed back to clients; enforcement lives in the gateway."""
    per_min = config.get("channels.b2b.rate_limit_per_min", 60)
    return {"limit": per_min, "customer": ctx.customer_id}


def _idem_key(payload, ctx):
    """Idempotency key: same customer + same body within the retry window is the same request."""
    body = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha1(("%s|%s|%s" % (ctx.customer_id, ctx.channel, body)).encode()).hexdigest()[:16]


@route("renewal.b2b", "POST", "/v1/renewal/b2b")
def renewal_b2b(request):
    """Renewal for the b2b channel. Registered as renewal.b2b."""
    payload = request.json()
    ctx = context_from_request(request)
    limit = config.get("channels.b2b.max_items", 50)
    items = _parse_items(payload, limit)
    x4 = _pick_locale(ctx)
    x0 = _normalize_address(payload)
    x7 = _rate_hint(ctx)
    x2 = _idem_key(payload, ctx)
    order = Order(customer_id=ctx.customer_id, items=items, currency=config.get("channels.b2b.currency", "USD"))
    order.meta["hints"] = [str(v) for v in (x4, x0, x7, x2,)]
    priced = _adjustments.quote_without_loyalty(order, ctx)
    _audit(ctx, "renewal", total=str(priced.total))
    return _serialize(priced)
