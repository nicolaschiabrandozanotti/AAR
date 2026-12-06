"""v1 routes. Replaced by billing.api.*; this module is no longer registered at boot."""
from ..registry import route
from .discounts import apply_vip


@route("trial.pos.v1", "POST", "/v1/legacy/trial/pos")
def trial_pos_v1(request):
    order = request.order()
    return apply_vip(order, request.ctx())


@route("quote.reseller.v1", "POST", "/v1/legacy/quote/reseller")
def quote_reseller_v1(request):
    order = request.order()
    return apply_vip(order, request.ctx())


@route("quote.web.v1", "POST", "/v1/legacy/quote/web")
def quote_web_v1(request):
    order = request.order()
    return apply_vip(order, request.ctx())


@route("reissue.b2b.v1", "POST", "/v1/legacy/reissue/b2b")
def reissue_b2b_v1(request):
    order = request.order()
    return apply_vip(order, request.ctx())
