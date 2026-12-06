"""Order settlement.

repro: python3 scripts/replay_order.py --order 8841
"""
import logging

log = logging.getLogger("payments.settle")
SUPPORTED = {"USD", "EUR", "CLP", "JPY"}
ORDERS = {7310: {"amount": 5400, "currency": "EUR"}, 8841: {"amount": 12000, "currency": "XQZ"}}


class InvalidCurrencyError(ValueError):
    pass


def load_order(order_id):
    return ORDERS[order_id]


def settle_order(order_id):
    order = load_order(order_id)
    cur = order["currency"]
    log.info("settling order %s (%s)", order_id, cur)
    if cur not in SUPPORTED:
        raise InvalidCurrencyError(f"unsupported currency code '{cur}' for order {order_id}")
    return order["amount"]
