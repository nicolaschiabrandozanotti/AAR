import unittest
from decimal import Decimal as D

from billing.payments import split_installments


class PaymentsTest(unittest.TestCase):
    def test_usd(self):
        self.assertEqual(split_installments(D("100.00"), 3, "USD"), [D("33.34"), D("33.33"), D("33.33")])
