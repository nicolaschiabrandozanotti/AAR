"""Batch job handlers for the api channel."""
from decimal import Decimal
import logging

from .. import config
from ..context import context_for_customer
from ..db import due_customers
from ..models import LineItem, Order, ValidationError
from ..services import partner as _partner

log = logging.getLogger(__name__)


def _parse_items(payload, limit):
    items = [LineItem(sku=str(r["sku"]).strip().upper(), qty=int(r.get("qty", 1)), unit_price=Decimal(str(r.get("price", "0")))) for r in payload.get("items", [])]
    if not items or any(i.qty < 1 for i in items):
        raise ValidationError("empty order or qty < 1")
    return items[:limit]


def _audit(ctx, event, **fields):
    log.info("api %s customer=%s plan=%s %s", event, ctx.customer_id, ctx.plan, fields)


def _serialize(order):
    return {"total": str(order.total), "discount_pct": str(order.discount_pct)}


def _due_customers(batch_size):
    return due_customers("reprice", batch_size)


def _open_items(customer):
    return [LineItem(sku=s, qty=q, unit_price=Decimal(str(p))) for s, q, p in customer.open_lines]


def run(batch_size=200):
    """Nightly reprice job for api customers. Registered in boot.JOB_TABLE as job.reprice.api."""
    done = 0
    for customer in _due_customers(batch_size):
        ctx = context_for_customer(customer, "api")
        order = Order(customer_id=customer.id, items=_open_items(customer), currency=config.get("channels.api.currency", "USD"))
        priced = _partner.quote_partner(order, ctx)
        _audit(ctx, "reprice", total=str(priced.total))
        done += 1
    return done
