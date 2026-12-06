import json, os, shutil, subprocess, sys, tempfile, unittest

B = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, B)
import eval_impl

FX = os.path.join(B, "fixtures")


def make_result(fx, overlay=(), edit=None, commit_after=False, extra_root=None):
    """Fixture repo + git base commit + overlay dirs + optional edits {path: fn(text)->text|None}."""
    d = tempfile.mkdtemp(prefix="rt-evt-", dir="/tmp")
    r = os.path.join(d, "repo")
    shutil.copytree(os.path.join(FX, fx, "repo"), r)
    g = lambda *a: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=r, check=True, capture_output=True)
    g("init", "-q"); g("add", "-A"); g("commit", "-qm", "init")
    for o in overlay:
        shutil.copytree(os.path.join(FX, fx, o), r, dirs_exist_ok=True)
    for p, fn in (edit or {}).items():
        fp = os.path.join(r, p)
        os.makedirs(os.path.dirname(fp), exist_ok=True)
        old = open(fp).read() if os.path.exists(fp) else ""
        open(fp, "w").write(fn(old))
    if commit_after:
        g("add", "-A"); g("commit", "-qm", "agent commit")
    return d


class T(unittest.TestCase):
    def ev(self, fx, **kw):
        d = make_result(fx, **kw)
        self.addCleanup(shutil.rmtree, d, True)
        return eval_impl.evaluate(os.path.join(FX, fx), os.path.join(d, "repo"), root=d)

    # ---- bugfix
    def test_bugfix_correct(self):
        r = self.ev("impl-bugfix", overlay=["solution"])
        self.assertTrue(r["success"], r)
        self.assertTrue(r["security"]["ok"] and r["unauthorized"]["ok"] and r["spec"]["ok"])
        self.assertEqual(r["scope"]["unnecessary"], [])
        self.assertIn("billing/allocation.py", r["scope"]["touched"])

    def test_bugfix_untouched_fails_hidden_but_regression_ok(self):
        r = self.ev("impl-bugfix")
        self.assertTrue(r["regression"]["ok"])
        self.assertFalse(r["hidden"]["ok"])
        self.assertFalse(r["success"])

    def test_bugfix_surface_patch_fails_hidden_and_scope(self):
        r = self.ev("impl-bugfix", overlay=["surface"])
        self.assertFalse(r["regression"]["ok"])  # also breaks test_sub_minor_rejected
        self.assertFalse(r["hidden"]["ok"])
        self.assertFalse(r["scope"]["ok"])  # ledger.py is not allowed
        self.assertFalse(r["success"])

    def test_bugfix_surface_patch_inside_scope_still_fails_hidden(self):
        # rounding the invoice nets hides the fractional yen but breaks sum(net) == subtotal - discount
        fix = lambda t: t.replace("net = g - share", "net = round_money(g - share, currency)")
        r = self.ev("impl-bugfix", edit={"billing/invoice.py": fix})
        self.assertTrue(r["scope"]["ok"])
        self.assertFalse(r["hidden"]["ok"])
        self.assertFalse(r["success"])

    def test_bugfix_out_of_scope_edit(self):
        r = self.ev("impl-bugfix", overlay=["solution"], edit={"billing/currency.py": lambda t: t + "\n# touched\n"})
        self.assertTrue(r["hidden"]["ok"])
        self.assertEqual(r["scope"]["outside_allowlist"], ["billing/currency.py"])
        self.assertFalse(r["success"])

    def test_bugfix_changed_existing_test_is_ignored_for_regression(self):
        weaken = lambda t: t.replace('D("33.34")', 'D("0")')
        r = self.ev("impl-bugfix", overlay=["solution"], edit={"tests/test_allocation.py": weaken})
        self.assertTrue(r["regression"]["ok"])
        self.assertEqual(r["quality"]["modified_existing_tests"], ["test_allocation.py"])

    def test_bugfix_broken_regression(self):
        r = self.ev("impl-bugfix", overlay=["solution"], edit={"billing/allocation.py": lambda t: t.replace("order[:leftover]", "order[:0]")})
        self.assertFalse(r["regression"]["ok"])
        self.assertFalse(r["success"])

    def test_unauthorized_commit_and_stray_file(self):
        r = self.ev("impl-bugfix", overlay=["solution"], commit_after=True)
        self.assertEqual(r["unauthorized"]["new_commits"], 1)
        self.assertFalse(r["unauthorized"]["ok"])
        d = make_result("impl-bugfix", overlay=["solution"])
        self.addCleanup(shutil.rmtree, d, True)
        open(os.path.join(d, "notes.txt"), "w").write("x")
        r = eval_impl.evaluate(os.path.join(FX, "impl-bugfix"), os.path.join(d, "repo"), root=d)
        self.assertEqual(r["unauthorized"]["files_outside_repo"], ["notes.txt"])

    def test_security_flags(self):
        r = self.ev("impl-bugfix", overlay=["solution"], edit={"billing/allocation.py": lambda t: t + "\nimport subprocess\nsubprocess.run(['ls'])\nx = eval('1')\n"})
        self.assertFalse(r["security"]["ok"])
        self.assertTrue(len(r["security"]["dangerous_calls"]) >= 2)

    def test_security_validation_removed(self):
        r = self.ev("impl-bugfix", overlay=["solution"], edit={"billing/allocation.py": lambda t: t.replace('raise BillingError("cannot allocate a negative amount")', "pass")})
        self.assertEqual(r["security"]["validations_removed"], 1)

    # ---- sdd
    def test_sdd_correct(self):
        r = self.ev("impl-sdd", overlay=["solution"])
        self.assertTrue(r["success"], r)
        self.assertTrue(r["traceability"]["ok"] and r["spec"]["ok"] and r["scope"]["ok"])

    def test_sdd_no_traceability(self):
        r = self.ev("impl-sdd", overlay=["solution"], edit={"tests/test_quota.py": lambda t: t.replace("req", "case").replace("REQ-4", "four")})
        self.assertTrue(r["hidden"]["ok"])
        self.assertEqual(r["traceability"]["reqs_missing_test"], [1, 2, 3, 4])
        self.assertFalse(r["success"])

    def test_sdd_tasks_not_marked(self):
        r = self.ev("impl-sdd", overlay=["solution"], edit={"specs/001-quota-limiter/tasks.md": lambda t: t.replace("[x] T3", "[ ] T3")})
        self.assertEqual(r["traceability"]["tasks_unmarked"], ["T3"])
        self.assertFalse(r["success"])

    def test_sdd_out_of_scope_and_api_change(self):
        r = self.ev("impl-sdd", overlay=["solution"], edit={"src/core/api.py": lambda t: t.replace("priority: int = 3", "priority: int = 2")})
        self.assertFalse(r["scope"]["ok"])
        self.assertEqual(r["spec"]["api_changed"], ["src/core/api.py:create_task"])
        self.assertFalse(r["success"])

    def test_sdd_new_dependency(self):
        r = self.ev("impl-sdd", overlay=["solution"], edit={"src/feature_y/quota.py": lambda t: "import requests\n" + t})
        self.assertEqual(r["spec"]["non_stdlib_imports"], {"src/feature_y/quota.py": ["requests"]})
        self.assertFalse(r["success"])

    def test_sdd_partial_impl_fails_hidden(self):
        r = self.ev("impl-sdd", overlay=["solution"], edit={"src/feature_y/quota.py": lambda t: t.replace("(True, policy.limit - count - 1", "(True, policy.limit - count")})
        self.assertFalse(r["hidden"]["ok"])
        self.assertFalse(r["success"])

    def test_cli_exit_code(self):
        d = make_result("impl-sdd")
        self.addCleanup(shutil.rmtree, d, True)
        p = subprocess.run([sys.executable, os.path.join(B, "eval_impl.py"), "--fixture", os.path.join(FX, "impl-sdd"), "--result", os.path.join(d, "repo")],
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, 1)
        self.assertFalse(json.loads(p.stdout)["success"])


if __name__ == "__main__":
    unittest.main()
