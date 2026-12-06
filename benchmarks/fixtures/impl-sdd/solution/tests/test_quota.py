import unittest

from src.feature_y import QuotaPolicy, QuotaTracker


class QuotaTest(unittest.TestCase):
    def test_req1_policy_validation(self):
        with self.assertRaises(ValueError):
            QuotaPolicy(0, 1)

    def test_req2_window(self):
        q = QuotaTracker(QuotaPolicy(1, 10))
        self.assertTrue(q.check("u", 0).allowed)
        self.assertFalse(q.check("u", 1).allowed)

    def test_req3_isolation(self):
        q = QuotaTracker(QuotaPolicy(1, 10))
        q.check("a", 0)
        self.assertTrue(q.check("b", 0).allowed)

    def test_req4_usage_reset(self):
        """REQ-4: usage and reset."""
        q = QuotaTracker(QuotaPolicy(2, 10))
        q.check("a", 0)
        q.reset()
        self.assertEqual(q.usage("a", 1), 0)
