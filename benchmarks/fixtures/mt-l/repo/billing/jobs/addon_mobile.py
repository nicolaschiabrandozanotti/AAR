"""Batch job handlers for the mobile channel."""
from datetime import date
from decimal import Decimal
import hashlib
import json
import logging
import re

from .. import config
from ..context import context_for_customer
from ..db import due_customers
from ..models import LineItem, Order, ValidationError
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
    log.info("billing.mobile %s customer=%s plan=%s %s", event, ctx.customer_id, ctx.plan, fields)


def _serialize(order):
    return {"total": str(order.total), "currency": order.currency, "lines": len(order.items),
            "discount_pct": str(order.discount_pct), "meta": order.meta}


def _idem_key(payload, ctx):
    """Idempotency key: same customer + same body within the retry window is the same request."""
    body = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha1(("%s|%s|%s" % (ctx.customer_id, ctx.channel, body)).encode()).hexdigest()[:24]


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


_COUPON_RE = re.compile(r"^[A-Z0-9]{5,10}$")


def _coupon_code(payload):
    """Return the coupon code as typed by the customer (validated shape only, no lookup)."""
    code = str(payload.get("coupon") or "").strip().upper()
    if code and not _COUPON_RE.match(code):
        raise ValidationError("malformed coupon: %r" % code)
    return code or None


def _due_customers(batch_size):
    return due_customers("addon", batch_size)


def _open_items(customer):
    return [LineItem(sku=s, qty=q, unit_price=Decimal(str(p))) for s, q, p in customer.open_lines]


def run(batch_size=200):
    """Nightly addon job for mobile customers. Registered in boot.JOB_TABLE as job.addon.mobile."""
    done = 0
    for customer in _due_customers(batch_size):
        ctx = context_for_customer(customer, "mobile")
        order = Order(customer_id=customer.id, items=_open_items(customer), currency=config.get("channels.mobile.currency", "USD"))
        priced = _marketplace.reprice_marketplace(order, ctx)
        _audit(ctx, "addon", total=str(priced.total))
        done += 1
    return done
