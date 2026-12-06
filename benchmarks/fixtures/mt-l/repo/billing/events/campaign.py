"""Event handlers for the campaign channel."""
from datetime import date
from decimal import Decimal
import logging

from .. import config
from ..context import context_from_event
from ..models import LineItem, Order, ValidationError
from ..registry import on_event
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
    log.info("billing.campaign %s customer=%s plan=%s %s", event, ctx.customer_id, ctx.plan, fields)


def _serialize(order):
    return {"total": str(order.total), "currency": order.currency, "lines": len(order.items),
            "discount_pct": str(order.discount_pct), "meta": order.meta}


def _parse_period(payload):
    """Billing period as (start, end) dates; open-ended periods are rejected."""
    try:
        start = date.fromisoformat(payload["period_start"])
        end = date.fromisoformat(payload["period_end"])
    except (KeyError, ValueError):
        raise ValidationError("period_start / period_end must be ISO dates")
    if end <= start or (end - start).days > 366:
        raise ValidationError("period out of range")
    return start, end


def _rate_hint(ctx):
    """Soft rate limit hint echoed back to clients; enforcement lives in the gateway."""
    per_min = config.get("channels.campaign.rate_limit_per_min", 240)
    return {"limit": per_min, "customer": ctx.customer_id}


def _attach_metadata(order, payload):
    meta = payload.get("metadata") or {}
    order.meta.update({k: str(v)[:128] for k, v in meta.items() if k.startswith("x_")})
    order.meta["source"] = "@@ch@@"
    return order


def _normalize_address(payload):
    """Normalize the shipping block; missing optional keys become empty strings."""
    raw = payload.get("address") or {}
    addr = {k: str(raw.get(k, "")).strip() for k in ("line1", "line2", "city", "shipping_zone", "country")}
    if not addr["country"]:
        raise ValidationError("address.country is required for campaign orders")
    addr["country"] = addr["country"].upper()[:2]
    return addr


@on_event("evt.reorder.campaign")
def on_reorder_campaign(event):
    """React to reorder events from campaign. Registered as evt.reorder.campaign."""
    payload = event.get("payload", {})
    ctx = context_from_event(event)
    limit = config.get("channels.campaign.max_items", 50)
    items = _parse_items(payload, limit)
    x6 = _parse_period(payload)
    x7 = _rate_hint(ctx)
    x0 = _normalize_address(payload)
    order = Order(customer_id=ctx.customer_id, items=items, currency=config.get("channels.campaign.currency", "USD"))
    order = _attach_metadata(order, payload)
    order.meta["hints"] = [str(v) for v in (x6, x7, x0,)]
    priced = _support.finalize_support(order, ctx)
    _audit(ctx, "reorder", total=str(priced.total))
    return _serialize(priced)
