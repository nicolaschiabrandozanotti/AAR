from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class LineItem:
    sku: str
    unit_price: Decimal
    quantity: int
    tax_category: str = "standard"


@dataclass(frozen=True)
class Discount:
    kind: str  # "percent" or "fixed"
    value: Decimal
    code: str = ""


@dataclass(frozen=True)
class LineResult:
    sku: str
    gross: Decimal
    discount_share: Decimal
    net: Decimal
    tax: Decimal
    total: Decimal


@dataclass(frozen=True)
class Invoice:
    currency: str
    lines: tuple
    subtotal: Decimal
    discount: Decimal
    tax: Decimal
    total: Decimal
