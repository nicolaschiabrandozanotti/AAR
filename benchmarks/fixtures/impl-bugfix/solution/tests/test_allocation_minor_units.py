import unittest
from decimal import Decimal as D

from billing.allocation import allocate


class MinorUnitAllocation(unittest.TestCase):
    def test_jpy_shares_are_whole_yen(self):
        self.assertEqual(allocate(D("100"), [1, 1, 1], "JPY"), [D("34"), D("33"), D("33")])
