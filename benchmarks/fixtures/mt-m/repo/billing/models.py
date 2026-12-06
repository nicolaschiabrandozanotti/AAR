"""Plain data holders shared by every layer."""
from dataclasses import dataclass, field
from decimal import Decimal


class ValidationError(ValueError):
    pass


@dataclass
class LineItem:
    sku: str
    qty: int
    unit_price: Decimal


@dataclass
class Order:
    customer_id: str
    items: list
    currency: str = "USD"
    discount_pct: Decimal = Decimal("0")
    meta: dict = field(default_factory=dict)

    @property
    def subtotal(self):
        return sum(i.unit_price * i.qty for i in self.items)

    @property
    def total(self):
        return (self.subtotal * (Decimal(100) - self.discount_pct) / Decimal(100)).quantize(Decimal("0.01"))


@dataclass
class Ctx:
    customer_id: str
    plan: str = "basic"
    region: str = "US"
    channel: str = "web"
