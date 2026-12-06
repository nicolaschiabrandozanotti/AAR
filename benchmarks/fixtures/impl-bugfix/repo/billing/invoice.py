from decimal import Decimal

from .allocation import allocate
from .discounts import discount_amount
from .errors import BillingError
from .models import Invoice, LineResult
from .rounding import round_money
from .tax import line_tax, rate_for


def build_invoice(items, currency, region="US", discount=None, prices_include_tax=False):
    """Price ``items``: allocate the discount over lines, then tax each line."""
    if not items:
        raise BillingError("empty invoice")
    gross = [round_money(i.unit_price * i.quantity, currency) for i in items]
    subtotal = sum(gross, Decimal(0))
    disc_total = discount_amount(discount, subtotal, currency) if discount else Decimal(0)
    if disc_total:
        shares = allocate(disc_total, gross, currency)
    else:
        shares = [Decimal(0)] * len(gross)
    lines = []
    for item, g, share in zip(items, gross, shares):
        net = g - share
        tax = line_tax(net, rate_for(region, item.tax_category), currency, prices_include_tax)
        total = net if prices_include_tax else net + tax
        lines.append(LineResult(item.sku, g, share, net, tax, total))
    return Invoice(
        currency,
        tuple(lines),
        subtotal,
        disc_total,
        sum((l.tax for l in lines), Decimal(0)),
        sum((l.total for l in lines), Decimal(0)),
    )
