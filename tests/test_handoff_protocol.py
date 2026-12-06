import json, os, re, subprocess, sys, tempfile, unittest

import test_hook as _th
_H = _th.T
from test_statusline import SL

LINE = ("Reporte para Alex (AAR-T-abc123, aar v1.3.0 UX, contra Claude Code 2.1.337). status: PARTIAL. "
        "Sin Bash en esta sesion: ...")


class T(unittest.TestCase):
    setUp, run_hook, stop, rd = _H.setUp, _H.run_hook, _H.stop, _H.rd

    def handoff(self, text, ty="aar:researcher", aid="a1"):
        self.stop(ty, text, aid=aid)
        return self.rd("canary.json")["checks"]["handoff"], self.rd("state.json")

    def test_researcher_inline_status_is_format_not_pass(self):
        c, st = self.handoff(LINE)
        self.assertEqual(c["status"], "FORMAT")
        self.assertIn("inline, not on its own line (format)", c["detail"])
        self.assertEqual(st["agent_status"]["a1"], "PARTIAL")
        self.assertEqual(st.get("handoff_fails", 0), 0)
        self.assertEqual(st["protocol_fails"], 1)
        self.assertEqual(self.rd("events.json")["protocol_format"], 1)

    def test_absent_status_still_fail(self):
        c, st = self.handoff("All good, nothing to report.")
        self.assertEqual(c["status"], "FAIL")
        self.assertEqual(st["handoff_fails"], 1)
        self.assertNotIn("protocol_fails", st)

    def test_conflicting_inline_statuses_fail(self):
        c, st = self.handoff("Report. status: PASS. Later I think status: REWORK.")
        self.assertEqual(c["status"], "FAIL")
        self.assertEqual(st["handoff_fails"], 1)

    def test_proper_line_still_pass(self):
        c, st = self.handoff("status: PASS\nok")
        self.assertEqual(c["status"], "PASS")

    def test_statusline_separates_dimensions(self):
        d = tempfile.mkdtemp()
        sd = os.path.join(d, "state", "ok1")
        os.makedirs(sd)
        now = __import__("time").time()
        ch = {"handoff": {"status": "FORMAT", "ts": now}, "recall": {"status": "PASS", "ts": now}}
        ch.update({n: {"status": "NOT_CHECKED", "ts": now} for n in ("instruction", "scope", "compaction", "recovery")})
        json.dump({"checks": ch}, open(os.path.join(sd, "canary.json"), "w"))
        json.dump({"protocol_fails": 1}, open(os.path.join(sd, "state.json"), "w"))
        p = subprocess.run([sys.executable, SL], input='{"session_id":"ok1","context_window":{"used_percentage":26}}',
                           capture_output=True, text=True, env={**os.environ, "AAR_HOME": d, "CLAUDE_CONFIG_DIR": d})
        out = p.stdout
        self.assertRegex(out, r"(?i)ctx 26%.*HEALTHY")
        self.assertIn("canary 2/6 checked", out)
        self.assertIn("proto 1 fmt", out)
        self.assertNotIn("CANARY FAIL", out)
        self.assertNotIn("DEGRADED", out)

    def test_status_after_line_15_is_fail(self):
        c, st = self.handoff("\n".join(["intro"] * 15) + "\nReport. status: PASS.")
        self.assertEqual(c["status"], "FAIL")

    def test_prose_status_not_recovered(self):
        c, st = self.handoff("my status: PASS is great")
        self.assertEqual(c["status"], "FAIL")

    def test_format_keeps_unnotified_fail_and_resets_streak(self):
        self.handoff("nothing here", aid="b1")
        c, st = self.handoff(LINE, aid="b2")
        self.assertEqual(c["status"], "FAIL")  # nobody was told about the FAIL yet
        self.assertEqual(st["handoff_fails"], 0)  # but the agent did report a status: streak reset

    def test_statusline_format_plus_real_fail(self):
        d = tempfile.mkdtemp()
        sd = os.path.join(d, "state", "ok1")
        os.makedirs(sd)
        now = __import__("time").time()
        json.dump({"checks": {"handoff": {"status": "FORMAT", "ts": now}, "scope": {"status": "FAIL", "ts": now}}}, open(os.path.join(sd, "canary.json"), "w"))
        json.dump({"protocol_fails": 2}, open(os.path.join(sd, "state.json"), "w"))
        out = subprocess.run([sys.executable, SL], input='{"session_id":"ok1","context_window":{"used_percentage":26}}', capture_output=True, text=True,
                             env={**os.environ, "AAR_HOME": d, "CLAUDE_CONFIG_DIR": d}).stdout
        self.assertIn("proto 2 fmt", out)
        self.assertIn("FAIL scope", out)
        self.assertNotIn("CANARY", out)

    def test_agent_contracts_state_first_line(self):
        for f in os.listdir(os.path.join(os.path.dirname(__file__), "..", "plugin", "agents")):
            t = open(os.path.join(os.path.dirname(__file__), "..", "plugin", "agents", f)).read()
            self.assertIn("the first line is exactly `status:", t, f)
del _H  # keep the hook suite from being collected twice


if __name__ == "__main__":
    unittest.main()
