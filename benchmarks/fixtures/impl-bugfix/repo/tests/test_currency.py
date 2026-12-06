import unittest
from decimal import Decimal

from billing.currency import minor_unit
from billing.errors import UnknownCurrency


class CurrencyTest(unittest.TestCase):
    def test_minor_units(self):
        self.assertEqual(minor_unit("USD"), Decimal("0.01"))
        self.assertEqual(minor_unit("JPY"), Decimal("1"))
        self.assertEqual(minor_unit("KWD"), Decimal("0.001"))

    def test_unknown(self):
        with self.assertRaises(UnknownCurrency):
            minor_unit("XXX")
