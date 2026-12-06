"""Batch job handlers for the web channel."""
from datetime import date
from decimal import Decimal
import logging
import re

from .. import config
from ..context import context_for_customer
from ..db import due_customers
from ..models import LineItem, Order, ValidationError
from ..services import wholesale as _wholesale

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
    log.info("billing.web %s customer=%s plan=%s %s", event, ctx.customer_id, ctx.plan, fields)


def _serialize(order):
    return {"total": str(order.total), "currency": order.currency, "lines": len(order.items),
            "discount_pct": str(order.discount_pct), "meta": order.meta}


_LOCALES = {"US": "en_US", "BR": "pt_BR", "EU": "en_GB", "MX": "es_MX"}


def _pick_locale(ctx):
    """Locale used for receipts; falls back to the channel default from config."""
    return _LOCALES.get(ctx.region) or config.get("channels.web.locale", "en_US")


def _attach_metadata(order, payload):
    meta = payload.get("metadata") or {}
    order.meta.update({k: str(v)[:64] for k, v in meta.items() if k.startswith("x_")})
    order.meta["source"] = "@@ch@@"
    return order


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


_COUPON_RE = re.compile(r"^[A-Z0-9]{6,13}$")


def _coupon_code(payload):
    """Return the coupon code as typed by the customer (validated shape only, no lookup)."""
    code = str(payload.get("coupon") or "").strip().upper()
    if code and not _COUPON_RE.match(code):
        raise ValidationError("malformed coupon: %r" % code)
    return code or None


def _due_customers(batch_size):
    return due_customers("trial", batch_size)


def _open_items(customer):
    return [LineItem(sku=s, qty=q, unit_price=Decimal(str(p))) for s, q, p in customer.open_lines]


def run(batch_size=200):
    """Nightly trial job for web customers. Registered in boot.JOB_TABLE as job.trial.web."""
    done = 0
    for customer in _due_customers(batch_size):
        ctx = context_for_customer(customer, "web")
        order = Order(customer_id=customer.id, items=_open_items(customer), currency=config.get("channels.web.currency", "USD"))
        priced = _wholesale.quote_wholesale(order, ctx)
        _audit(ctx, "trial", total=str(priced.total))
        done += 1
    return done
