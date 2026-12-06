"""Batch job handlers for the marketplace channel."""
from decimal import Decimal
import hashlib
import json
import logging

from .. import config
from ..context import context_for_customer
from ..db import due_customers
from ..models import LineItem, Order, ValidationError
from ..services import subscriptions as _subscriptions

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
    log.info("billing.marketplace %s customer=%s plan=%s %s", event, ctx.customer_id, ctx.plan, fields)


def _serialize(order):
    return {"total": str(order.total), "currency": order.currency, "lines": len(order.items),
            "discount_pct": str(order.discount_pct), "meta": order.meta}


def _idem_key(payload, ctx):
    """Idempotency key: same customer + same body within the retry window is the same request."""
    body = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha1(("%s|%s|%s" % (ctx.customer_id, ctx.channel, body)).encode()).hexdigest()[:16]


def _attach_metadata(order, payload):
    meta = payload.get("metadata") or {}
    order.meta.update({k: str(v)[:256] for k, v in meta.items() if k.startswith("x_")})
    order.meta["source"] = "@@ch@@"
    return order


def _rate_hint(ctx):
    """Soft rate limit hint echoed back to clients; enforcement lives in the gateway."""
    per_min = config.get("channels.marketplace.rate_limit_per_min", 60)
    return {"limit": per_min, "customer": ctx.customer_id}


def _check_limits(items, limit):
    total_qty = sum(i.qty for i in items)
    if len(items) > limit:
        raise ValidationError("too many lines (%d > %d)" % (len(items), limit))
    if total_qty > limit * 10:
        raise ValidationError("total quantity %d exceeds the channel ceiling" % total_qty)
    return total_qty


def _due_customers(batch_size):
    return due_customers("upgrade", batch_size)


def _open_items(customer):
    return [LineItem(sku=s, qty=q, unit_price=Decimal(str(p))) for s, q, p in customer.open_lines]


def run(batch_size=200):
    """Nightly upgrade job for marketplace customers. Registered in boot.JOB_TABLE as job.upgrade.marketplace."""
    done = 0
    for customer in _due_customers(batch_size):
        ctx = context_for_customer(customer, "marketplace")
        order = Order(customer_id=customer.id, items=_open_items(customer), currency=config.get("channels.marketplace.currency", "USD"))
        priced = _subscriptions.finalize_subscriptions(order, ctx)
        _audit(ctx, "upgrade", total=str(priced.total))
        done += 1
    return done
