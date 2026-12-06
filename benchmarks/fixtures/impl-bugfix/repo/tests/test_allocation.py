import unittest
from decimal import Decimal as D

from billing.allocation import allocate
from billing.errors import BillingError


class AllocationTest(unittest.TestCase):
    def test_even_split_usd(self):
        self.assertEqual(allocate(D("100.00"), [1, 1, 1], "USD"), [D("33.34"), D("33.33"), D("33.33")])

    def test_weighted_sum_exact(self):
        shares = allocate(D("10.00"), [D("19.99"), D("5.50")], "EUR")
        self.assertEqual(sum(shares), D("10.00"))

    def test_invalid(self):
        with self.assertRaises(BillingError):
            allocate(D("1.00"), [0, 0], "USD")
        with self.assertRaises(BillingError):
            allocate(D("-1.00"), [1], "USD")
