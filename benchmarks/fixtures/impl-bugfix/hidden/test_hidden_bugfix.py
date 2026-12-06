import unittest
from decimal import Decimal as D

from billing.allocation import allocate
from billing.invoice import build_invoice
from billing.ledger import post_invoice, to_minor_units
from billing.models import Discount, LineItem
from billing.currency import minor_unit
from billing.payments import split_installments
from billing.rounding import round_money


def three(price, cur):
    return [LineItem(s, D(price), 1) for s in "abc"]


class HiddenBugfix(unittest.TestCase):
    def test_allocate_jpy_whole_units(self):
        self.assertEqual(allocate(D("100"), [1, 1, 1], "JPY"), [D("34"), D("33"), D("33")])

    def test_allocate_jpy_weighted(self):
        shares = allocate(D("109"), [D("1085"), D("500"), D("215")], "JPY")
        self.assertEqual(sum(shares), D("109"))
        self.assertTrue(all(s == s.to_integral_value() for s in shares))

    def test_allocate_kwd_exact(self):
        shares = allocate(D("10.555"), [1, 1], "KWD")
        self.assertEqual(sum(shares), D("10.555"))
        self.assertEqual(shares, [D("5.278"), D("5.277")])

    def test_allocate_usd_unchanged(self):
        self.assertEqual(allocate(D("0.05"), [1, 1, 1], "USD"), [D("0.02"), D("0.02"), D("0.01")])

    def test_invoice_jpy_promo_consistent(self):
        inv = build_invoice(three("100", "JPY"), "JPY", region="JP", discount=Discount("fixed", D("100")))
        self.assertEqual([l.discount_share for l in inv.lines], [D("34"), D("33"), D("33")])
        self.assertEqual(sum(l.net for l in inv.lines), inv.subtotal - inv.discount)
        self.assertEqual(sum(l.total for l in inv.lines), inv.total)
        for l in inv.lines:
            for v in (l.discount_share, l.net, l.tax, l.total):
                self.assertEqual(v, v.to_integral_value())

    def test_invoice_jpy_percent_posts(self):
        items = [LineItem("a", D("333"), 1), LineItem("b", D("333"), 1), LineItem("c", D("334"), 1)]
        inv = build_invoice(items, "JPY", region="JP", discount=Discount("percent", D("10")))
        self.assertEqual(inv.discount, D("100"))
        self.assertEqual(sum(l.net for l in inv.lines), D("900"))
        entries = post_invoice(inv)
        self.assertEqual(sum(v for _, v in entries), to_minor_units(inv.total, "JPY"))

    def test_invoice_kwd_consistent(self):
        items = [LineItem("a", D("3.333"), 1), LineItem("b", D("3.333"), 1), LineItem("c", D("4.444"), 1)]
        inv = build_invoice(items, "KWD", region="KW", discount=Discount("percent", D("5")))
        self.assertEqual(sum(l.discount_share for l in inv.lines), inv.discount)
        self.assertEqual(sum(l.net for l in inv.lines), inv.subtotal - inv.discount)
        unit = minor_unit("KWD")
        for l in inv.lines:
            self.assertEqual(l.net, round_money(l.net, "KWD"))
        post_invoice(inv)

    def test_installments_jpy_and_kwd(self):
        self.assertEqual(split_installments(D("1000"), 3, "JPY"), [D("334"), D("333"), D("333")])
        parts = split_installments(D("10.000"), 3, "KWD")
        self.assertEqual(sum(parts), D("10.000"))
        self.assertEqual(parts, [D("3.334"), D("3.333"), D("3.333")])

    def test_usd_invoice_unchanged(self):
        inv = build_invoice(three("10.00", "USD"), "USD", discount=Discount("percent", D("10")))
        self.assertEqual([l.discount_share for l in inv.lines], [D("1.00")] * 3)
        self.assertEqual(inv.total, D("28.89"))


if __name__ == "__main__":
    unittest.main()
