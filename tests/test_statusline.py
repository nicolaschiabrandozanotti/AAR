import json, os, subprocess, sys, tempfile, time, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SL = os.path.join(HERE, "..", "plugin", "runtime", "statusline.py")
AAR = os.path.join(HERE, "..", "plugin", "runtime", "aar.py")
IN10 = '{"session_id":"ok1","context_window":{"used_percentage":10,"current_usage":{"input_tokens":1000}}}'


class T(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp()
        self.h = os.path.join(self.t, "h")
        self.sd = os.path.join(self.h, "state", "ok1")
        self.env = {**os.environ, "AAR_HOME": self.h, "CLAUDE_CONFIG_DIR": os.path.join(self.t, "c")}

    def run_(self, raw, cli=None):
        p = subprocess.run(cli or [sys.executable, SL], input=raw, capture_output=True, text=True, env=self.env)
        self.assertEqual(p.returncode, 0, p.stderr)
        return p.stdout.strip()

    def wr(self, name, data, raw=False):
        os.makedirs(self.sd, exist_ok=True)
        with open(os.path.join(self.sd, name), "w") as f:
            f.write(data if raw else json.dumps(data))

    def chk(self, checks, inp, want, nowant=None):
        self.wr("canary.json", {"checks": checks})
        out = self.run_(inp)
        self.assertRegex(out, want)
        if nowant:
            self.assertNotRegex(out, nowant)
        return out

    def test_bad_sid_touches_nothing(self):
        self.run_('{"session_id":"../../x","context_window":{"used_percentage":10}}')
        self.assertFalse(os.path.exists(os.path.join(self.h, "state")) and os.listdir(os.path.join(self.h, "state")))
        self.assertFalse(os.path.exists(os.path.join(self.t, "x")))

    def test_healthy_no_canary_and_ctx_json(self):
        out = self.run_(IN10)
        self.assertIn("HEALTHY", out)
        self.assertNotIn("CANARY", out)
        with open(os.path.join(self.sd, "ctx.json")) as f:
            c = json.load(f)
        self.assertEqual((c["state"], c["pct"], c["tokens"]), ("HEALTHY", 10, 1000))

    def test_levels_and_abs_tokens(self):
        self.assertIn("WARNING", self.run_('{"session_id":"ok1","context_window":{"used_percentage":75}}'))
        self.assertIn("CHECKPOINT ADVISED", self.run_('{"session_id":"ok1","context_window":{"used_percentage":86}}'))
        big = '{"session_id":"ok1","context_window":{"used_percentage":10,"current_usage":{"input_tokens":260000}}}'
        self.assertIn("WARNING", self.run_(big))
        os.makedirs(self.h, exist_ok=True)
        with open(os.path.join(self.h, "config.json"), "w") as f:
            json.dump({"abs_tokens": {"monitor": 1000, "warning": 2000, "critical": 3000}}, f)
        self.assertIn("CRITICAL", self.run_(big))
        with open(os.path.join(self.h, "config.json"), "w") as f:
            f.write("{garbage")  # invalid config: defaults, no crash
        self.assertIn("WARNING", self.run_(big))

    def test_canary_aggregate(self):
        now = time.time()
        P = lambda ts=None: {"status": "PASS", "ts": ts or now}
        self.chk({"a": P(), "b": {"status": "NOT_CHECKED", "ts": now}}, IN10, r"HEALTHY.*canary 1/2 checked 0m", "DEGRADED")
        self.chk({"a": P(), "instruction": {"status": "FAIL", "ts": now}}, IN10, r"HEALTHY.*canary 2/2 checked.*FAIL instruction", "DEGRADED")
        self.chk({"compaction": {"status": "UNKNOWN", "ts": now}}, IN10, r"HEALTHY.*canary 1/1 checked UNKNOWN", "DEGRADED")  # missing data never degrades
        self.chk({"compaction": {"status": "FAIL", "ts": now}}, IN10, r"HEALTHY.*FAIL compaction", "DEGRADED")
        self.chk({"scope": {"status": "FAIL", "ts": now}, "handoff": {"status": "FAIL", "ts": now}}, IN10,
                 r"HEALTHY.*canary 2/2 checked.*FAIL (scope,handoff|handoff,scope)", "DEGRADED")
        hf = {"handoff": {"status": "FAIL", "ts": now}}
        self.wr("state.json", {"handoff_fails": 1})
        self.chk(hf, IN10, r"HEALTHY.*FAIL handoff", "DEGRADED")
        self.wr("state.json", {"handoff_fails": 2})
        self.chk(hf, IN10, r"HEALTHY.*FAIL handoff", "DEGRADED")  # no context evidence: failures only
        self.wr("state.json", {"handoff_fails": 2, "compactions": 1})
        self.chk(hf, IN10, r"DEGRADED.*FAIL handoff", "HEALTHY")
        os.remove(os.path.join(self.sd, "state.json"))
        self.chk({"a": P(now - 3600)}, IN10, r"canary 1/1 checked STALE 60m")
        self.chk({"a": {"status": "UNKNOWN", "ts": now}, "b": P()}, IN10, r"canary 2/2 checked UNKNOWN")
        self.chk({"a": {"status": "NOT_CHECKED", "ts": now}}, IN10, r"canary 0/1 checked", r" 0m")
        self.chk({"a": P()}, '{"session_id":"ok1","context_window":{"used_percentage":75}}', r"WARNING.*canary 1/1 checked", "HEALTHY")

    def test_enf_separate_and_not_degrading(self):
        self.wr("events.json", {"enforcement_blocks": 3, "policy_violations": 1})
        self.chk({"instruction": {"status": "PASS", "ts": time.time(), "detail": "enforced"}}, IN10,
                 r"HEALTHY.*canary 1/1 checked 0m.*CMP 0 \| ENF 3", "DEGRADED")
        self.wr("events.json", {"enforcement_blocks": 0})
        self.assertNotIn("ENF", self.run_(IN10))

    def test_old_and_corrupt_canary(self):
        for raw in ('{"status":"PASS","fails_consecutivos":0}', "garbage", "[1]", '{"checks":{"a":"x"}}'):
            self.wr("canary.json", raw, raw=True)
            out = self.run_(IN10)
            self.assertIn("HEALTHY", out, raw)
            self.assertNotIn("CANARY", out, raw)

    def test_off_and_garbage_stdin(self):
        os.makedirs(self.h)
        open(os.path.join(self.h, "OFF"), "w").close()
        self.assertIn("AAR OFF", self.run_(IN10))
        self.assertIn("CTX N/A", self.run_("not json"))
        self.assertIn("CTX N/A", self.run_(""))

    def test_rate_limits_model_effort(self):
        out = self.run_('{"model":{"display_name":"Opus"},"effort":{"level":"high"},"context_window":{"used_percentage":10.9},'
                        '"rate_limits":{"five_hour":{"used_percentage":12.7},"seven_day":{"used_percentage":3}}}')
        self.assertTrue(out.startswith("OPUS·HIGH | CTX 10% | HEALTHY"), out)
        self.assertTrue(out.endswith("5H 12% 7D 3%"), out)

    def test_wrap_command(self):
        os.makedirs(self.h)
        with open(os.path.join(self.h, "config.json"), "w") as f:
            json.dump({"statusline": {"wrap_command": "echo WRAPPED"}}, f)
        self.assertTrue(self.run_(IN10).startswith("WRAPPED N/A | CTX"), self.run_(IN10))
        with open(os.path.join(self.h, "config.json"), "w") as f:
            json.dump({"statusline": {"wrap_command": "exit 3"}}, f)  # failing wrapped command: just omitted
        self.assertTrue(self.run_(IN10).startswith("N/A | CTX"))

    def test_cli_statusline_subcommand(self):
        self.assertIn("HEALTHY", self.run_(IN10, [sys.executable, AAR, "statusline"]))


if __name__ == "__main__":
    unittest.main()
