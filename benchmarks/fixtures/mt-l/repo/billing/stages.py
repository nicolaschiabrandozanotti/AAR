"""Multi-stage pricing used by channels that also accrue loyalty points."""
from .pricing import price_order as _price


def run(order, ctx, vip=True):
    order = _price(order, ctx, vip=vip)
    order.meta["points"] = int(order.total // 10)
    return order
