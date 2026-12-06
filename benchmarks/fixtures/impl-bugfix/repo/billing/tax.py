from decimal import Decimal

from .config import DEFAULT_REGION, TAX_RATES
from .rounding import round_money


def rate_for(region, category):
    rates = TAX_RATES.get(region) or TAX_RATES[DEFAULT_REGION]
    return rates.get(category, rates["standard"])


def line_tax(net, rate, currency, inclusive=False):
    """Tax for a line. With ``inclusive`` the price already contains the tax."""
    if inclusive:
        return round_money(net - net / (Decimal(1) + rate), currency)
    return round_money(net * rate, currency)
