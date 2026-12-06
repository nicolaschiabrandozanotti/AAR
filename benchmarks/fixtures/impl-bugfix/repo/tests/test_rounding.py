import unittest
from decimal import Decimal as D

from billing.rounding import round_money


class RoundingTest(unittest.TestCase):
    def test_half_up(self):
        self.assertEqual(round_money(D("1.005"), "USD"), D("1.01"))
        self.assertEqual(round_money(D("0.5"), "JPY"), D("1"))
        self.assertEqual(round_money(D("1.0005"), "KWD"), D("1.001"))
