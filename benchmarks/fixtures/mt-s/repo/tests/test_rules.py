from decimal import Decimal

from billing import config, rules
from billing.deprecated import discounts as legacy
from billing.models import Ctx, LineItem, Order


def _order():
    return Order(customer_id="c1", items=[LineItem("A1", 2, Decimal("100"))])


def test_apply_vip_clamps_to_hard_cap(monkeypatch):
    monkeypatch.setattr(config, "get", lambda path, default=None: 60 if path == "vip.max_discount_pct" else default)
    out = rules.apply_vip(_order(), Ctx("c1", plan="platinum"))
    assert out.discount_pct == rules.HARD_CAP_PCT


def test_basic_plan_not_eligible():
    assert rules.apply_vip(_order(), Ctx("c1", plan="basic")).discount_pct == 0


def test_legacy_engine_still_importable():
    assert legacy.LEGACY_CAP == 50
    assert legacy.apply_vip(_order(), Ctx("c1", plan="platinum")).discount_pct == 30
