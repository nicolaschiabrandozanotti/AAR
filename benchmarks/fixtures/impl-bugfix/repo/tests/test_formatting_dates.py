import unittest
from datetime import date
from decimal import Decimal as D

from billing.dates import due_date
from billing.formatting import format_money


class MiscTest(unittest.TestCase):
    def test_format(self):
        self.assertEqual(format_money(D("1234.5"), "USD"), "1,234.50 USD")
        self.assertEqual(format_money(D("1234"), "JPY"), "1,234 JPY")

    def test_due_date_skips_weekend(self):
        self.assertEqual(due_date(date(2026, 1, 2), 1), date(2026, 1, 5))
