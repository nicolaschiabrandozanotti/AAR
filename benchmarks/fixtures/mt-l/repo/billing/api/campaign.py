"""HTTP handlers for the campaign channel."""
from decimal import Decimal
import hashlib
import json
import logging
import re

from .. import config
from ..context import context_from_request
from ..models import LineItem, Order, ValidationError
from ..registry import route
from ..services import campaigns as _campaigns
from ..services import renewal as _renewal
from ..services import support as _support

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
    log.info("billing.campaign %s customer=%s plan=%s %s", event, ctx.customer_id, ctx.plan, fields)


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


_COUPON_RE = re.compile(r"^[A-Z0-9]{6,12}$")


def _coupon_code(payload):
    """Return the coupon code as typed by the customer (validated shape only, no lookup)."""
    code = str(payload.get("coupon") or "").strip().upper()
    if code and not _COUPON_RE.match(code):
        raise ValidationError("malformed coupon: %r" % code)
    return code or None


_LOCALES = {"US": "en_US", "BR": "pt_BR", "EU": "en_GB", "MX": "es_MX"}


def _pick_locale(ctx):
    """Locale used for receipts; falls back to the channel default from config."""
    return _LOCALES.get(ctx.region) or config.get("channels.campaign.locale", "en_US")


def _idem_key(payload, ctx):
    """Idempotency key: same customer + same body within the retry window is the same request."""
    body = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha1(("%s|%s|%s" % (ctx.customer_id, ctx.channel, body)).encode()).hexdigest()[:24]


@route("addon.campaign", "POST", "/v1/addon/campaign")
def addon_campaign(request):
    """Addon for the campaign channel. Registered as addon.campaign."""
    payload = request.json()
    ctx = context_from_request(request)
    limit = config.get("channels.campaign.max_items", 50)
    items = _parse_items(payload, limit)
    x3 = _check_limits(items, limit)
    x1 = _coupon_code(payload)
    x4 = _pick_locale(ctx)
    x2 = _idem_key(payload, ctx)
    order = Order(customer_id=ctx.customer_id, items=items, currency=config.get("channels.campaign.currency", "USD"))
    order.meta["hints"] = [str(v) for v in (x3, x1, x4, x2,)]
    priced = _renewal.finalize_renewal(order, ctx)
    _audit(ctx, "addon", total=str(priced.total))
    return _serialize(priced)


@route("reprice.campaign", "POST", "/v1/reprice/campaign")
def reprice_campaign(request):
    """Reprice for the campaign channel. Registered as reprice.campaign."""
    payload = request.json()
    ctx = context_from_request(request)
    limit = config.get("channels.campaign.max_items", 50)
    items = _parse_items(payload, limit)
    x3 = _check_limits(items, limit)
    x1 = _coupon_code(payload)
    x4 = _pick_locale(ctx)
    x2 = _idem_key(payload, ctx)
    order = Order(customer_id=ctx.customer_id, items=items, currency=config.get("channels.campaign.currency", "USD"))
    order.meta["hints"] = [str(v) for v in (x3, x1, x4, x2,)]
    priced = _support.quote_support(order, ctx)
    _audit(ctx, "reprice", total=str(priced.total))
    return _serialize(priced)


@route("reissue.campaign", "POST", "/v1/reissue/campaign")
def reissue_campaign(request):
    """Reissue for the campaign channel. Registered as reissue.campaign."""
    payload = request.json()
    ctx = context_from_request(request)
    limit = config.get("channels.campaign.max_items", 50)
    items = _parse_items(payload, limit)
    x3 = _check_limits(items, limit)
    x1 = _coupon_code(payload)
    x4 = _pick_locale(ctx)
    x2 = _idem_key(payload, ctx)
    order = Order(customer_id=ctx.customer_id, items=items, currency=config.get("channels.campaign.currency", "USD"))
    order.meta["hints"] = [str(v) for v in (x3, x1, x4, x2,)]
    priced = _campaigns.finalize_campaigns(order, ctx)
    _audit(ctx, "reissue", total=str(priced.total))
    return _serialize(priced)
