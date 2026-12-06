"""Batch job handlers for the support channel."""
from decimal import Decimal
import logging
import re

from .. import config
from ..context import context_for_customer
from ..db import due_customers
from ..models import LineItem, Order, ValidationError
from ..services import campaigns as _campaigns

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
    log.info("billing.support %s customer=%s plan=%s %s", event, ctx.customer_id, ctx.plan, fields)


def _serialize(order):
    return {"total": str(order.total), "currency": order.currency, "lines": len(order.items),
            "discount_pct": str(order.discount_pct), "meta": order.meta}


def _attach_metadata(order, payload):
    meta = payload.get("metadata") or {}
    order.meta.update({k: str(v)[:256] for k, v in meta.items() if k.startswith("x_")})
    order.meta["source"] = "@@ch@@"
    return order


_LOCALES = {"US": "en_US", "BR": "pt_BR", "EU": "en_GB", "MX": "es_MX"}


def _pick_locale(ctx):
    """Locale used for receipts; falls back to the channel default from config."""
    return _LOCALES.get(ctx.region) or config.get("channels.support.locale", "en_US")


def _rate_hint(ctx):
    """Soft rate limit hint echoed back to clients; enforcement lives in the gateway."""
    per_min = config.get("channels.support.rate_limit_per_min", 60)
    return {"limit": per_min, "customer": ctx.customer_id}


_COUPON_RE = re.compile(r"^[A-Z0-9]{5,11}$")


def _coupon_code(payload):
    """Return the coupon code as typed by the customer (validated shape only, no lookup)."""
    code = str(payload.get("coupon") or "").strip().upper()
    if code and not _COUPON_RE.match(code):
        raise ValidationError("malformed coupon: %r" % code)
    return code or None


def _due_customers(batch_size):
    return due_customers("reissue", batch_size)


def _open_items(customer):
    return [LineItem(sku=s, qty=q, unit_price=Decimal(str(p))) for s, q, p in customer.open_lines]


def run(batch_size=200):
    """Nightly reissue job for support customers. Registered in boot.JOB_TABLE as job.reissue.support."""
    done = 0
    for customer in _due_customers(batch_size):
        ctx = context_for_customer(customer, "support")
        order = Order(customer_id=customer.id, items=_open_items(customer), currency=config.get("channels.support.currency", "USD"))
        priced = _campaigns.reprice_campaigns(order, ctx)
        _audit(ctx, "reissue", total=str(priced.total))
        done += 1
    return done
