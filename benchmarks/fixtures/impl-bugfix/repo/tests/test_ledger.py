import unittest
from decimal import Decimal as D

from billing.invoice import build_invoice
from billing.ledger import post_invoice, to_minor_units
from billing.models import Discount, LineItem


class LedgerTest(unittest.TestCase):
    def test_minor_units(self):
        self.assertEqual(to_minor_units(D("12.34"), "USD"), 1234)
        self.assertEqual(to_minor_units(D("500"), "JPY"), 500)

    def test_sub_minor_rejected(self):
        with self.assertRaises(ValueError):
            to_minor_units(D("1.5"), "JPY")

    def test_post_usd_with_discount(self):
        items = [LineItem("a", D("10.00"), 1), LineItem("b", D("20.00"), 1)]
        inv = build_invoice(items, "USD", discount=Discount("percent", D("15")))
        entries = post_invoice(inv)
        self.assertEqual(sum(v for _, v in entries), to_minor_units(inv.total, "USD"))
