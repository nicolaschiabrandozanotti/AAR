"""Retired discount engine (pre-2023). Superseded by billing.rules; do not import from live code."""
import configparser
import os

LEGACY_CAP = 50
_INI = os.path.join(os.path.dirname(__file__), "..", "..", "config", "legacy_discounts.ini")


def _legacy_cap():
    cp = configparser.ConfigParser()
    cp.read(_INI)
    return cp.getint("vip", "cap", fallback=LEGACY_CAP)


def apply_vip(order, ctx):
    """Old VIP discount: flat percentage by plan, capped by legacy_discounts.ini (not by billing.rules)."""
    pct = {"gold": 15, "platinum": 30}.get(ctx.plan, 0)
    order.discount_pct = min(pct, _legacy_cap())
    return order
