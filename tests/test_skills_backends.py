import json, os, subprocess, sys, tempfile, unittest
from pathlib import Path

AAR = str(Path(__file__).resolve().parent.parent / "plugin" / "runtime" / "aar.py")


def run(args, t, **kw):
    env = dict(os.environ, AAR_HOME=t + "/h", CLAUDE_CONFIG_DIR=t + "/c")
    return subprocess.run([sys.executable, AAR] + args, capture_output=True, text=True, env=env, cwd=t, timeout=60, **kw)


class T(unittest.TestCase):
    def test_no_data_exits_0_with_available_false(self):
        with tempfile.TemporaryDirectory() as t:
            for a in (["ux", "lifecycle", "status", "--json"], ["metrics", "--summary", "--json"]):
                r = run(a, t)
                self.assertEqual(r.returncode, 0, (a, r.stderr))
                d = json.loads(r.stdout)
                self.assertIs(d["available"], False)
                self.assertTrue(d["reason"])

    def test_statusline_status_json_is_side_effect_free(self):
        with tempfile.TemporaryDirectory() as t:
            r = run(["statusline", "status", "--json"], t)
            self.assertEqual(r.returncode, 0, r.stderr)
            d = json.loads(r.stdout)
            for k in ("command", "is_aar", "wrapped_command", "previous_backup", "would_wrap"):
                self.assertIn(k, d)
            self.assertFalse(d["is_aar"])
            self.assertFalse(os.path.exists(t + "/h/bin"), "no shim installed")
            self.assertFalse(os.path.exists(t + "/c/settings.json"))
            os.makedirs(t + "/c")
            json.dump({"statusLine": {"type": "command", "command": "echo hi"}}, open(t + "/c/settings.json", "w"))
            d = json.loads(run(["statusline", "status", "--json"], t).stdout)
            self.assertEqual(d["command"], "echo hi")
            self.assertTrue(d["would_wrap"])

    def test_learn_forget_id_exact(self):
        with tempfile.TemporaryDirectory() as t:
            for bad in ("--id", "abc", "../../x", "ZZZZZZZZZZ", "0123456789a"):
                r = run(["learn", "forget", "--id", bad] if bad != "--id" else ["learn", "forget", "--id"], t)
                self.assertNotEqual(r.returncode, 0, bad)
            r = run(["learn", "forget", "--id", "0123456789"], t)
            self.assertEqual(r.returncode, 1)  # well-formed but unknown


class Audit(unittest.TestCase):
    def test_learn_forget_extra_args_rejected(self):
        with tempfile.TemporaryDirectory() as t:
            for a in (["forget", "--all", "junk"], ["forget", "a", "b"], ["forget"]):
                self.assertEqual(run(["learn"] + a, t).returncode, 2, a)

    def test_session_scoped_snooze_and_status(self):
        with tempfile.TemporaryDirectory() as t:
            for sid in ("aaaaaaaa-1", "bbbbbbbb-2"):
                os.makedirs(f"{t}/h/state/{sid}")
            r = run(["ux", "lifecycle", "snooze", "--session", "aaaaaaaa-1", "10"], t)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIsNotNone(json.load(open(f"{t}/h/state/aaaaaaaa-1/state.json")).get("lc_snooze_until"))
            self.assertFalse(os.path.exists(f"{t}/h/state/bbbbbbbb-2/state.json"))
            for bad in ("../x", "cccccccc-3", "AB"):
                self.assertEqual(run(["ux", "lifecycle", "status", "--json", "--session", bad], t).returncode, 2, bad)
            self.assertEqual(json.loads(run(["ux", "lifecycle", "status", "--json", "--session", "bbbbbbbb-2"], t).stdout)["session"], "bbbbbbbb-2")

    def test_notice_has_session_and_no_handoff_flags(self):
        sys.path.insert(0, str(Path(AAR).parent))
        import lifecycle
        txt = lifecycle.render({"state": "CRITICAL", "reasons": [], "action": "prepare_clear"}, {"session": "aaaaaaaa-1"}, "en")
        self.assertIn("--session aaaaaaaa-1", txt)
        self.assertIn("ask the user to type /aar:handoff", txt)
        self.assertNotRegex(txt, r"handoff\s+--")

    def test_statusline_format_goes_stale(self):
        sys.path.insert(0, str(Path(AAR).parent))
        import statusline
        ck = {"checks": {"handoff": {"status": "FORMAT", "ts": 1}}}
        self.assertEqual(statusline.canary(ck, 5000)[0], "STALE")

    def test_statusline_instruction_fail_alone_not_degraded(self):
        with tempfile.TemporaryDirectory() as t:
            sd = t + "/h/state/dddddddd-4"
            os.makedirs(sd)
            import time
            json.dump({"checks": {"instruction": {"status": "FAIL", "ts": time.time()}}}, open(sd + "/canary.json", "w"))
            env = dict(os.environ, AAR_HOME=t + "/h", CLAUDE_CONFIG_DIR=t + "/c")
            raw = json.dumps({"session_id": "dddddddd-4", "model": {"display_name": "M"},
                              "context_window": {"used_percentage": 10, "context_window_size": 200000}})
            r = subprocess.run([sys.executable, AAR, "statusline"], input=raw, capture_output=True, text=True, env=env, cwd=t, timeout=30)
            self.assertIn("HEALTHY", r.stdout, r.stdout)
            self.assertNotIn("DEGRADED", r.stdout)
