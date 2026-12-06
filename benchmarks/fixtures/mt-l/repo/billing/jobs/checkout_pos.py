"""Batch job handlers for the pos channel."""
from datetime import date
from decimal import Decimal
import logging
import re

from .. import config
from ..context import context_for_customer
from ..db import due_customers
from ..models import LineItem, Order, ValidationError
from ..services import bundles as _bundles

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
    log.info("billing.pos %s customer=%s plan=%s %s", event, ctx.customer_id, ctx.plan, fields)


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
    if end <= start or (end - start).days > 31:
        raise ValidationError("period out of range")
    return start, end


_COUPON_RE = re.compile(r"^[A-Z0-9]{5,11}$")


def _coupon_code(payload):
    """Return the coupon code as typed by the customer (validated shape only, no lookup)."""
    code = str(payload.get("coupon") or "").strip().upper()
    if code and not _COUPON_RE.match(code):
        raise ValidationError("malformed coupon: %r" % code)
    return code or None


def _check_limits(items, limit):
    total_qty = sum(i.qty for i in items)
    if len(items) > limit:
        raise ValidationError("too many lines (%d > %d)" % (len(items), limit))
    if total_qty > limit * 10:
        raise ValidationError("total quantity %d exceeds the channel ceiling" % total_qty)
    return total_qty


def _rate_hint(ctx):
    """Soft rate limit hint echoed back to clients; enforcement lives in the gateway."""
    per_min = config.get("channels.pos.rate_limit_per_min", 240)
    return {"limit": per_min, "customer": ctx.customer_id}


def _due_customers(batch_size):
    return due_customers("checkout", batch_size)


def _open_items(customer):
    return [LineItem(sku=s, qty=q, unit_price=Decimal(str(p))) for s, q, p in customer.open_lines]


def run(batch_size=200):
    """Nightly checkout job for pos customers. Registered in boot.JOB_TABLE as job.checkout.pos."""
    done = 0
    for customer in _due_customers(batch_size):
        ctx = context_for_customer(customer, "pos")
        order = Order(customer_id=customer.id, items=_open_items(customer), currency=config.get("channels.pos.currency", "USD"))
        priced = _bundles.quote_bundles(order, ctx)
        _audit(ctx, "checkout", total=str(priced.total))
        done += 1
    return done
