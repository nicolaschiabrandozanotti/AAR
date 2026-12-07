import json, os, subprocess, sys, tempfile, time, unittest
os.environ.pop("CLAUDE_CODE_SESSION_ID", None)  # the suite must not depend on the host session

import warnings
import test_hook as _th

warnings.simplefilter("ignore", ResourceWarning)

RT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "plugin", "runtime")
sys.path.insert(0, RT)
import lifecycle as L  # noqa: E402

CFG = {"abs_tokens": {"monitor": 150000, "warning": 250000, "critical": 400000},
       "lifecycle": {"cooldown_turns": 6, "cooldown_minutes": 20, "snooze_minutes": 30, "growth_window": 5}}


def sig(**kw):
    return {"pct": 10, "tokens": 1000, "growth": 0.0, "compactions": 0, "canary_degraded": [], "cache_cold": False, "loop_warnings": 0,
            "active_agents": [], "implementer_active": False, "checkpoint_age_s": 60.0, "protocol_format": 0, **kw}


class Pure(unittest.TestCase):
    def ev(self, **kw):
        return L.evaluate(sig(**kw), CFG)

    def test_monitor_silent(self):
        d = self.ev(pct=55)
        self.assertEqual((d["state"], d["notify"]), ("MONITOR", False))

    def test_warning_silent_when_stable_with_checkpoint(self):
        self.assertFalse(self.ev(pct=75, tokens=200000)["notify"])

    def test_warning_notifies_on_fast_growth(self):
        d = self.ev(pct=75, tokens=200000, growth=30000.0)
        self.assertTrue(d["notify"])
        self.assertEqual(d["action"], "checkpoint")
        self.assertTrue(self.ev(pct=75, tokens=200000, checkpoint_age_s=None)["notify"])
        self.assertTrue(self.ev(pct=75, tokens=200000, compactions=1)["notify"])

    def test_critical_notifies_once_then_cooldown(self):
        d, st = self.ev(pct=90, tokens=300000), {}
        self.assertTrue(d["notify"])
        self.assertEqual(d["action"], "prepare_compact")
        self.assertTrue(L.gate(d, st, 1000, CFG, 3))
        self.assertFalse(L.gate(d, st, 1010, CFG, 4))
        self.assertFalse(L.gate(d, st, 1000 + 3600, CFG, 5))  # minutes elapsed, turns not
        self.assertTrue(L.gate(d, st, 1000 + 3600, CFG, 10))

    def test_escalation_breaks_cooldown(self):
        st = {}
        self.assertTrue(L.gate(self.ev(pct=75, tokens=200000, checkpoint_age_s=None), st, 1000, CFG, 1))
        self.assertTrue(L.gate(self.ev(pct=90), st, 1001, CFG, 2))
        self.assertTrue(L.gate(self.ev(pct=90, compactions=1), st, 1002, CFG, 3))  # new reason
        self.assertTrue(L.gate(self.ev(pct=96), st, 1003, CFG, 4))

    def test_snooze_suppresses_until_expiry_except_exhausted(self):
        st = {"lc_snooze_until": 2000}
        self.assertFalse(L.gate(self.ev(pct=90), st, 1000, CFG, 1))
        self.assertTrue(L.gate(self.ev(pct=97), st, 1000, CFG, 1))
        self.assertTrue(L.gate(self.ev(pct=90), {"lc_snooze_until": 2000}, 2001, CFG, 1))

    def test_implementer_active_defers(self):
        st = {}
        self.assertFalse(L.gate(self.ev(pct=90, implementer_active=True), st, 1000, CFG, 1))
        self.assertTrue(L.gate(self.ev(pct=97, implementer_active=True), st, 1000, CFG, 1))
        self.assertTrue(L.gate(self.ev(pct=90), st, 1001, CFG, 2))

    def test_degraded_reasons_canary_vs_context(self):
        d = self.ev(pct=20, canary_degraded=["instruction"])
        self.assertEqual(d["state"], "MONITOR")
        self.assertFalse(d["notify"])
        self.assertIn("context not implicated", " ".join(d["reasons"]))
        d = self.ev(pct=20, compactions=1, canary_degraded=["compaction"])
        self.assertEqual(d["state"], "DEGRADED")
        self.assertTrue(d["notify"])
        self.assertTrue(any("compaction" in r for r in d["reasons"]))
        self.assertEqual(self.ev(pct=75, loop_warnings=2)["state"], "DEGRADED")

    def test_exhausted_recommends_clear_after_handoff(self):
        sg = sig(pct=97)
        d = L.evaluate(sg, CFG)
        self.assertEqual(d["action"], "preserve")
        for lg in ("en", "es"):
            line = [x for x in L.render(d, sg, lg).splitlines() if x.startswith(L.L10N[lg]["rec"])][0]  # the recommendation line, not the "never run" boilerplate
            self.assertIn("/clear", line)
            self.assertRegex(line.lower(), "handoff|traspaso")
        self.assertLess(L.render(d, sg, "en").index("Prepare clear"), L.render(d, sg, "en").index("Prepare compact"))

    def test_critical_after_one_compaction_recommends_clear(self):
        self.assertEqual(self.ev(pct=90, compactions=1)["action"], "prepare_clear")

    def test_critical_without_compaction_recommends_compact(self):
        self.assertEqual(self.ev(pct=90)["action"], "prepare_compact")

    def test_degraded_after_one_compaction_recommends_clear(self):
        d = self.ev(pct=20, compactions=1, canary_degraded=["compaction"])
        self.assertEqual((d["state"], d["action"]), ("DEGRADED", "prepare_clear"))

    def test_lifecycle_never_clears_for_protocol_only(self):
        d = self.ev(pct=20, protocol_format=5, canary_degraded=[])
        self.assertEqual((d["state"], d["action"], d["notify"]), ("HEALTHY", "none", False))
        d = self.ev(pct=20, protocol_format=5, canary_degraded=["handoff"])  # real handoff FAILs, no context evidence
        self.assertNotIn(d["state"], ("DEGRADED", "CRITICAL", "EXHAUSTED"))
        self.assertNotIn(d["action"], ("prepare_clear", "prepare_compact"))

    def test_no_data_silent_no_crash(self):
        d = self.ev(pct=None, tokens=None)
        self.assertEqual((d["state"], d["notify"]), ("UNKNOWN", False))  # no usage data is not health
        with tempfile.TemporaryDirectory() as t:
            s = L.signals(t, {"transcript_path": "/nonexistent"}, {}, CFG)
            self.assertIsNone(s["tokens"])
            self.assertIsNone(L.signals(t, {"transcript_path": 5}, {}, CFG)["tokens"])

    def test_no_ctx_json_uses_transcript_tail(self):
        with tempfile.TemporaryDirectory() as t:
            tp = os.path.join(t, "t.jsonl")
            with open(tp, "w") as f:
                f.write("x" * 100000 + "\n")
                f.write(json.dumps({"message": {"usage": {"input_tokens": 10, "cache_read_input_tokens": 260000}}}) + "\ngarbage\n")
            st = {"turns": 3}
            s = L.signals(t, {"transcript_path": tp}, st, CFG)
            self.assertEqual(s["tokens"], 260010)
            self.assertEqual(L.evaluate(s, CFG)["state"], "WARNING")
            self.assertEqual(st["lc_samples"], [[3, 260010]])

    def test_growth_from_samples(self):
        with tempfile.TemporaryDirectory() as t:
            st = {}
            for turn, tok in ((1, 100000), (2, 110000), (3, 130000)):
                st["turns"] = turn
                json.dump({"pct": 40, "tokens": tok}, open(os.path.join(t, "ctx.json"), "w"))
                s = L.signals(t, {}, st, CFG)
            self.assertEqual(s["growth"], 15000.0)

    def test_tail_tokens_robust(self):
        with tempfile.TemporaryDirectory() as t:
            tp = os.path.join(t, "t.jsonl")
            good = json.dumps({"message": {"usage": {"input_tokens": 7, "cache_read_input_tokens": 100}}})
            bad = [json.dumps({"message": {"usage": {"input_tokens": "x"}}}), json.dumps({"message": {"usage": {"input_tokens": 0}}}),
                   "{broken", json.dumps({"message": "str"}), json.dumps([1])]
            with open(tp, "w") as f:
                f.write('partial": 1}\n' + good + "\n" + "\n".join(bad) + "\n")
            self.assertEqual(L._tail_tokens(tp), 107)  # non-numeric, zero (synthetic) and broken lines are skipped
            open(tp, "w").write("\n".join(bad))
            self.assertIsNone(L._tail_tokens(tp))

    def test_stale_ctx_json_falls_back_to_transcript(self):
        with tempfile.TemporaryDirectory() as t:
            json.dump({"pct": 90, "tokens": 300000, "ts": 1000}, open(os.path.join(t, "ctx.json"), "w"))
            tp = os.path.join(t, "t.jsonl")
            open(tp, "w").write(json.dumps({"message": {"usage": {"input_tokens": 5000}}}) + "\n")
            s = L.signals(t, {"transcript_path": tp}, {}, CFG, now=1000 + 3600)
            self.assertEqual((s["pct"], s["tokens"]), (None, 5000))
            self.assertEqual(L.signals(t, {}, {}, CFG, now=1100)["pct"], 90)  # fresh: trusted

    def test_checkpoint_stale_or_pre_compaction_counts_absent(self):
        with tempfile.TemporaryDirectory() as t:
            ck = os.path.join(t, "checkpoint.md")
            open(ck, "w").write("x")
            mt = os.path.getmtime(ck)
            self.assertIsNotNone(L.signals(t, {}, {}, CFG, now=mt + 60)["checkpoint_age_s"])
            self.assertIsNone(L.signals(t, {}, {}, CFG, now=mt + 3 * 3600)["checkpoint_age_s"])
            self.assertIsNone(L.signals(t, {}, {"last_compact_ts": mt + 1}, CFG, now=mt + 60)["checkpoint_age_s"])

    def test_notice_never_contains_slash_command_execution_claims(self):
        d = self.ev(pct=90)
        for lang in ("en", "es"):
            txt = L.render(d, sig(pct=90, tokens=300000), lang)
            self.assertTrue(txt.startswith("AAR Context Warning"))
            self.assertIn("CTX CRITICAL", txt.splitlines()[0])
            self.assertIn("Never run /clear or /compact yourself", txt)


class Hook(unittest.TestCase):
    setUp, run_hook, wr, rd = _th.T.setUp, _th.T.run_hook, _th.T.wr, _th.T.rd

    def test_hook_end_to_end_user_prompt_submit(self):
        self.wr("ctx.json", {"state": "CRITICAL", "pct": 90, "tokens": 300000})
        out = self.run_hook("UserPromptSubmit")["additionalContext"]
        self.assertEqual(out.count("AAR Context Warning"), 1)
        self.assertIn("CTX CRITICAL", out)
        self.assertIsNone(self.run_hook("UserPromptSubmit"))

    def test_hook_no_ctx_json_does_not_crash(self):
        self.assertNotIn("Context Warning", self.run_hook("UserPromptSubmit", transcript_path="/nonexistent")["additionalContext"])

    def test_hook_implementer_active_defers_then_exhausted_breaks(self):
        self.run_hook("SubagentStart", agent_id="i1", agent_type="aar:implementer")
        self.wr("ctx.json", {"pct": 90, "tokens": 300000})
        out = self.run_hook("UserPromptSubmit")
        self.assertTrue(out is None or "AAR Context Warning" not in out["additionalContext"])
        self.wr("ctx.json", {"pct": 97, "tokens": 300000})
        self.assertIn("CTX EXHAUSTED", self.run_hook("UserPromptSubmit")["additionalContext"])


class Cli(unittest.TestCase):
    def test_status_and_snooze(self):
        r = tempfile.mkdtemp()
        sd = os.path.join(r, "state", "s1")
        os.makedirs(sd)
        now = time.time()
        json.dump({"ws": os.getcwd(), "proj": os.getcwd(), "turns": 2, "protocol_fails": 1}, open(os.path.join(sd, "state.json"), "w"))
        json.dump({"pct": 20, "tokens": 1000}, open(os.path.join(sd, "ctx.json"), "w"))
        json.dump({"checks": {"handoff": {"status": "FORMAT", "ts": now, "detail": "x (format)"}, "recall": {"status": "PASS", "ts": now},
                              "scope": {"status": "NOT_CHECKED", "ts": now}}}, open(os.path.join(sd, "canary.json"), "w"))
        env = {**os.environ, "AAR_HOME": r, "CLAUDE_CONFIG_DIR": r, "CLAUDE_CODE_SESSION_ID": "s1"}
        run = lambda *a: subprocess.run([sys.executable, os.path.join(RT, "aar.py"), "ux", "lifecycle", *a], capture_output=True, text=True, env=env)
        p = run("status", "--json")
        if p.returncode != 0 and "not available" in p.stderr:
            self.skipTest("ux dispatcher not present")
        self.assertEqual(p.returncode, 0, p.stderr)
        j = json.loads(p.stdout)
        self.assertEqual(j["context_health"], "HEALTHY")
        self.assertEqual(j["canary_coverage"], {"checked": 2, "total": 3, "not_checked": ["scope"]})
        self.assertEqual(j["protocol"]["format_deviations"], 1)
        self.assertEqual(j["failures"], [])
        self.assertEqual(run("snooze", "10").returncode, 0)
        u = json.load(open(os.path.join(sd, "state.json")))["lc_snooze_until"]
        self.assertTrue(now + 590 < u < now + 700)
        self.assertEqual(run("snooze", "x").returncode, 2)


if __name__ == "__main__":
    unittest.main()
