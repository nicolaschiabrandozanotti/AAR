"""v1 routes. Replaced by billing.api.*; this module is no longer registered at boot."""
from ..registry import route
from .discounts import apply_vip


@route("quote.reseller.v1", "POST", "/v1/legacy/quote/reseller")
def quote_reseller_v1(request):
    order = request.order()
    return apply_vip(order, request.ctx())


@route("quote.support.v1", "POST", "/v1/legacy/quote/support")
def quote_support_v1(request):
    order = request.order()
    return apply_vip(order, request.ctx())
