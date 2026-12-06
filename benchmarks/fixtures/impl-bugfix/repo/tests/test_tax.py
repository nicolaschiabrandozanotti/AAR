import unittest
from decimal import Decimal as D

from billing.tax import line_tax, rate_for


class TaxTest(unittest.TestCase):
    def test_exclusive(self):
        self.assertEqual(line_tax(D("100.00"), D("0.07"), "USD"), D("7.00"))
        self.assertEqual(line_tax(D("100"), D("0.10"), "JPY"), D("10"))

    def test_inclusive(self):
        self.assertEqual(line_tax(D("119.00"), D("0.19"), "EUR", inclusive=True), D("19.00"))

    def test_rate_fallback(self):
        self.assertEqual(rate_for("ZZ", "standard"), rate_for("US", "standard"))
