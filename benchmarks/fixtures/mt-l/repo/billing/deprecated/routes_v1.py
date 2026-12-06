"""v1 routes. Replaced by billing.api.*; this module is no longer registered at boot."""
from ..registry import route
from .discounts import apply_vip


@route("renewal.campaign.v1", "POST", "/v1/legacy/renewal/campaign")
def renewal_campaign_v1(request):
    order = request.order()
    return apply_vip(order, request.ctx())


@route("bundle.telesales.v1", "POST", "/v1/legacy/bundle/telesales")
def bundle_telesales_v1(request):
    order = request.order()
    return apply_vip(order, request.ctx())


@route("bundle.reseller.v1", "POST", "/v1/legacy/bundle/reseller")
def bundle_reseller_v1(request):
    order = request.order()
    return apply_vip(order, request.ctx())


@route("quote.partner.v1", "POST", "/v1/legacy/quote/partner")
def quote_partner_v1(request):
    order = request.order()
    return apply_vip(order, request.ctx())


@route("checkout.b2b.v1", "POST", "/v1/legacy/checkout/b2b")
def checkout_b2b_v1(request):
    order = request.order()
    return apply_vip(order, request.ctx())


@route("bundle.mobile.v1", "POST", "/v1/legacy/bundle/mobile")
def bundle_mobile_v1(request):
    order = request.order()
    return apply_vip(order, request.ctx())
