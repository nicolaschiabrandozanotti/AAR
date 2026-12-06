"""Batch job handlers for the marketplace channel."""
from decimal import Decimal
import logging

from .. import config
from ..context import context_for_customer
from ..db import due_customers
from ..models import LineItem, Order, ValidationError
from ..services import adjustments as _adjustments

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
    log.info("billing.marketplace %s customer=%s plan=%s %s", event, ctx.customer_id, ctx.plan, fields)


def _serialize(order):
    return {"total": str(order.total), "currency": order.currency, "lines": len(order.items),
            "discount_pct": str(order.discount_pct), "meta": order.meta}


_LOCALES = {"US": "en_US", "BR": "pt_BR", "EU": "en_GB", "MX": "es_MX"}


def _pick_locale(ctx):
    """Locale used for receipts; falls back to the channel default from config."""
    return _LOCALES.get(ctx.region) or config.get("channels.marketplace.locale", "en_US")


def _due_customers(batch_size):
    return due_customers("quote", batch_size)


def _open_items(customer):
    return [LineItem(sku=s, qty=q, unit_price=Decimal(str(p))) for s, q, p in customer.open_lines]


def run(batch_size=200):
    """Nightly quote job for marketplace customers. Registered in boot.JOB_TABLE as job.quote.marketplace."""
    done = 0
    for customer in _due_customers(batch_size):
        ctx = context_for_customer(customer, "marketplace")
        order = Order(customer_id=customer.id, items=_open_items(customer), currency=config.get("channels.marketplace.currency", "USD"))
        priced = _adjustments.estimate_refund(order, ctx)
        _audit(ctx, "quote", total=str(priced.total))
        done += 1
    return done
