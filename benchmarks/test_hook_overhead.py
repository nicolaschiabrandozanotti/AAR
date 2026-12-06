import os, sys, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import hook_overhead as H  # noqa: E402


class HookOverheadTest(unittest.TestCase):
    def test_runs_and_alternates_same_tree(self):
        root = os.path.dirname(HERE)
        r = H.run(root, root, 2)
        self.assertEqual(set(r), {"SessionStart", "PostToolUse Bash", "PostToolUse Read", "PreToolUse Bash"})
        for v in r.values():
            self.assertGreater(v["old"]["median_ms"], 0)
            self.assertIn("delta_p90_ms", v)


if __name__ == "__main__":
    unittest.main()
