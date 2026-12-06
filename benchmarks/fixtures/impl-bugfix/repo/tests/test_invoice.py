import unittest
from decimal import Decimal as D

from billing.errors import BillingError
from billing.invoice import build_invoice
from billing.models import Discount, LineItem


class InvoiceTest(unittest.TestCase):
    def test_usd_plain(self):
        inv = build_invoice([LineItem("a", D("10.00"), 2)], "USD")
        self.assertEqual(inv.subtotal, D("20.00"))
        self.assertEqual(inv.tax, D("1.40"))
        self.assertEqual(inv.total, D("21.40"))

    def test_usd_discount_sums(self):
        items = [LineItem("a", D("10.00"), 1), LineItem("b", D("10.00"), 1), LineItem("c", D("10.00"), 1)]
        inv = build_invoice(items, "USD", discount=Discount("percent", D("10")))
        self.assertEqual(inv.discount, D("3.00"))
        self.assertEqual(sum(l.discount_share for l in inv.lines), D("3.00"))
        self.assertEqual(inv.total, sum(l.total for l in inv.lines))

    def test_jpy_without_discount(self):
        inv = build_invoice([LineItem("a", D("100"), 3)], "JPY", region="JP")
        self.assertEqual(inv.total, D("330"))

    def test_inclusive_tax(self):
        inv = build_invoice([LineItem("a", D("119.00"), 1)], "EUR", region="DE", prices_include_tax=True)
        self.assertEqual((inv.tax, inv.total), (D("19.00"), D("119.00")))

    def test_empty(self):
        with self.assertRaises(BillingError):
            build_invoice([], "USD")
