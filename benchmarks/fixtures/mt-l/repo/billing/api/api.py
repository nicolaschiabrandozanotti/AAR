"""HTTP handlers for the api channel."""
from datetime import date
from decimal import Decimal
import logging

from .. import config
from .. import pricing as _pricing
from ..context import context_from_request
from ..models import LineItem, Order, ValidationError
from ..registry import route
from ..services import adjustments as _adjustments
from ..services import loyalty as _loyalty
from ..services import support as _support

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
    log.info("billing.api %s customer=%s plan=%s %s", event, ctx.customer_id, ctx.plan, fields)


def _serialize(order):
    return {"total": str(order.total), "currency": order.currency, "lines": len(order.items),
            "discount_pct": str(order.discount_pct), "meta": order.meta}


def _rate_hint(ctx):
    """Soft rate limit hint echoed back to clients; enforcement lives in the gateway."""
    per_min = config.get("channels.api.rate_limit_per_min", 240)
    return {"limit": per_min, "customer": ctx.customer_id}


def _parse_period(payload):
    """Billing period as (start, end) dates; open-ended periods are rejected."""
    try:
        start = date.fromisoformat(payload["period_start"])
        end = date.fromisoformat(payload["period_end"])
    except (KeyError, ValueError):
        raise ValidationError("period_start / period_end must be ISO dates")
    if end <= start or (end - start).days > 31:
        raise ValidationError("period out of range")
    return start, end


def _check_limits(items, limit):
    total_qty = sum(i.qty for i in items)
    if len(items) > limit:
        raise ValidationError("too many lines (%d > %d)" % (len(items), limit))
    if total_qty > limit * 3:
        raise ValidationError("total quantity %d exceeds the channel ceiling" % total_qty)
    return total_qty


_LOCALES = {"US": "en_US", "BR": "pt_BR", "EU": "en_GB", "MX": "es_MX"}


def _pick_locale(ctx):
    """Locale used for receipts; falls back to the channel default from config."""
    return _LOCALES.get(ctx.region) or config.get("channels.api.locale", "en_US")


@route("trial.api", "POST", "/v1/trial/api")
def trial_api(request):
    """Trial for the api channel. Registered as trial.api."""
    payload = request.json()
    ctx = context_from_request(request)
    limit = config.get("channels.api.max_items", 50)
    items = _parse_items(payload, limit)
    x7 = _rate_hint(ctx)
    x6 = _parse_period(payload)
    x3 = _check_limits(items, limit)
    x4 = _pick_locale(ctx)
    order = Order(customer_id=ctx.customer_id, items=items, currency=config.get("channels.api.currency", "USD"))
    order.meta["hints"] = [str(v) for v in (x7, x6, x3, x4,)]
    priced = _support.reprice_support(order, ctx)
    _audit(ctx, "trial", total=str(priced.total))
    return _serialize(priced)


@route("reissue.api", "POST", "/v1/reissue/api")
def reissue_api(request):
    """Reissue for the api channel. Registered as reissue.api."""
    payload = request.json()
    ctx = context_from_request(request)
    limit = config.get("channels.api.max_items", 50)
    items = _parse_items(payload, limit)
    x7 = _rate_hint(ctx)
    x6 = _parse_period(payload)
    x3 = _check_limits(items, limit)
    x4 = _pick_locale(ctx)
    order = Order(customer_id=ctx.customer_id, items=items, currency=config.get("channels.api.currency", "USD"))
    order.meta["hints"] = [str(v) for v in (x7, x6, x3, x4,)]
    priced = _loyalty.reprice_loyalty(order, ctx)
    _audit(ctx, "reissue", total=str(priced.total))
    return _serialize(priced)


@route("bundle.api", "POST", "/v1/bundle/api")
def bundle_api(request):
    """Bundle for the api channel. Registered as bundle.api."""
    payload = request.json()
    ctx = context_from_request(request)
    limit = config.get("channels.api.max_items", 50)
    items = _parse_items(payload, limit)
    x7 = _rate_hint(ctx)
    x6 = _parse_period(payload)
    x3 = _check_limits(items, limit)
    x4 = _pick_locale(ctx)
    order = Order(customer_id=ctx.customer_id, items=items, currency=config.get("channels.api.currency", "USD"))
    order.meta["hints"] = [str(v) for v in (x7, x6, x3, x4,)]
    priced = _pricing.price_order(order, ctx)
    _audit(ctx, "bundle", total=str(priced.total))
    return _serialize(priced)


@route("reprice.api", "POST", "/v1/reprice/api")
def reprice_api(request):
    """Reprice for the api channel. Registered as reprice.api."""
    payload = request.json()
    ctx = context_from_request(request)
    limit = config.get("channels.api.max_items", 50)
    items = _parse_items(payload, limit)
    x7 = _rate_hint(ctx)
    x6 = _parse_period(payload)
    x3 = _check_limits(items, limit)
    x4 = _pick_locale(ctx)
    order = Order(customer_id=ctx.customer_id, items=items, currency=config.get("channels.api.currency", "USD"))
    order.meta["hints"] = [str(v) for v in (x7, x6, x3, x4,)]
    priced = _adjustments.restate_period(order, ctx)
    _audit(ctx, "reprice", total=str(priced.total))
    return _serialize(priced)
