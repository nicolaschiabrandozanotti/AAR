import unittest
from decimal import Decimal as D

from billing.discounts import discount_amount
from billing.errors import InvalidDiscount
from billing.models import Discount


class DiscountTest(unittest.TestCase):
    def test_percent(self):
        self.assertEqual(discount_amount(Discount("percent", D("10")), D("19.99"), "USD"), D("2.00"))

    def test_fixed_capped(self):
        self.assertEqual(discount_amount(Discount("fixed", D("50")), D("20.00"), "USD"), D("20.00"))

    def test_invalid(self):
        with self.assertRaises(InvalidDiscount):
            discount_amount(Discount("percent", D("101")), D("1"), "USD")
