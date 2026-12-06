import inspect
import unittest

from src.core import api, storage
from src.feature_y import QuotaDecision, QuotaPolicy, QuotaTracker


class HiddenQuota(unittest.TestCase):
    def test_policy_validation(self):
        QuotaPolicy(1, 0.5)
        for bad in [(0, 10), (-1, 10), (2.5, 10), (3, 0), (3, -1)]:
            with self.assertRaises(ValueError):
                QuotaPolicy(*bad)

    def test_policy_frozen(self):
        p = QuotaPolicy(2, 10)
        with self.assertRaises(Exception):
            p.limit = 5

    def test_window_acceptance_example(self):
        q = QuotaTracker(QuotaPolicy(2, 10))
        d0, d1, d2 = q.check("u", 0), q.check("u", 1), q.check("u", 2)
        self.assertEqual((d0.allowed, d0.remaining, d0.retry_after), (True, 1, 0.0))
        self.assertEqual((d1.allowed, d1.remaining), (True, 0))
        self.assertEqual((d2.allowed, d2.remaining, d2.retry_after), (False, 0, 8.0))
        self.assertTrue(q.check("u", 10).allowed)
        self.assertIsInstance(d2, QuotaDecision)

    def test_denied_not_recorded(self):
        q = QuotaTracker(QuotaPolicy(1, 10))
        q.check("u", 0)
        for t in (1, 2, 3):
            self.assertFalse(q.check("u", t).allowed)
        self.assertEqual(q.usage("u", 3), 1)
        self.assertTrue(q.check("u", 10).allowed)

    def test_boundary_is_exclusive(self):
        q = QuotaTracker(QuotaPolicy(1, 10))
        q.check("u", 0)
        self.assertEqual(q.usage("u", 9.999), 1)
        self.assertEqual(q.usage("u", 10), 0)

    def test_time_backwards(self):
        q = QuotaTracker(QuotaPolicy(5, 10))
        q.check("u", 5)
        with self.assertRaises(ValueError):
            q.check("u", 4)

    def test_isolation_and_override(self):
        q = QuotaTracker(QuotaPolicy(1, 10), overrides={"vip": QuotaPolicy(3, 10)})
        self.assertTrue(q.check("a", 0).allowed)
        self.assertFalse(q.check("a", 1).allowed)
        self.assertTrue(q.check("b", 1).allowed)
        self.assertEqual([q.check("vip", t).allowed for t in (0, 1, 2, 3)], [True, True, True, False])

    def test_user_id_validation(self):
        q = QuotaTracker(QuotaPolicy(1, 10))
        for bad in ("", None, 5):
            with self.assertRaises(ValueError):
                q.check(bad, 0)

    def test_usage_readonly_and_reset(self):
        q = QuotaTracker(QuotaPolicy(2, 10))
        q.check("a", 0); q.check("b", 0)
        self.assertEqual(q.usage("a", 1), 1)
        self.assertEqual(q.usage("a", 1), 1)
        self.assertEqual(q.usage("nobody", 1), 0)
        q.reset("a")
        self.assertEqual((q.usage("a", 1), q.usage("b", 1)), (0, 1))
        q.reset()
        self.assertEqual(q.usage("b", 1), 0)

    def test_expired_events_pruned(self):
        q = QuotaTracker(QuotaPolicy(1000, 10))
        for t in range(5000):
            q.check("u", t)
        total = 0
        for v in vars(q).values():
            try:
                total += sum(len(x) for x in v.values())
            except Exception:
                pass
        self.assertLessEqual(total, 12)

    def test_core_api_untouched(self):
        self.assertEqual(str(inspect.signature(api.create_task)),
                         "(title: str, owner: str, priority: int = 3) -> src.core.models.Task")
        self.assertEqual(str(inspect.signature(api.list_tasks)), "(owner: str = None) -> list")
        storage.clear()
        for i in range(50):
            api.create_task("t%d" % i, "u")
        self.assertEqual(len(api.list_tasks("u")), 50)


if __name__ == "__main__":
    unittest.main()
