from decimal import Decimal

DEFAULT_REGION = "US"

TAX_RATES = {
    "US": {"standard": Decimal("0.07"), "food": Decimal("0.00")},
    "DE": {"standard": Decimal("0.19"), "food": Decimal("0.07")},
    "JP": {"standard": Decimal("0.10"), "food": Decimal("0.08")},
    "KW": {"standard": Decimal("0.00"), "food": Decimal("0.00")},
}
