import json, os, signal, warnings, subprocess, sys, tempfile, time, unittest

B = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(B, "fixtures"))
import gen_md, run

FAKE = r'''#!/usr/bin/env python3
import json, os, sys, time
a = sys.argv[1:]
if a == ["--version"]:
    print("9.9.9 (Fake)"); sys.exit(0)
d = os.environ["FAKE_DIR"]
open(d + "/argv.log", "a").write(json.dumps(a) + "\n")
m = os.environ.get("FAKE_MODE", "ok")
res = {"type": "result", "result": os.environ.get("FAKE_RESULT", ""), "total_cost_usd": float(os.environ.get("FAKE_COST", "0.1")),
       "usage": {"input_tokens": 1}, "modelUsage": {"claude-opus-x": {"inputTokens": 2, "outputTokens": 5, "cacheReadInputTokens": 300, "cacheCreationInputTokens": 700}}, "duration_ms": 5, "num_turns": 1, "is_error": False}
if m == "nocost": del res["total_cost_usd"]
if m == "nomodelusage": del res["modelUsage"]
if m == "fail": print("boom"); sys.exit(3)
if m == "failjson": print(json.dumps(res)); sys.exit(3)
if m == "trunc": print('{"type":"result","total_cost_usd":0.1,'); sys.exit(0)
if m == "collector": res["usage"] = "bad"
if m in ("sleep", "hang"):
    open(d + "/pid", "w").write(str(os.getpid())); open(d + "/started", "w").write("1"); time.sleep(60)
if m == "events":
    ev = [{"type": "system", "subtype": "init", "model": "claude-opus-x", "agents": ["Explore", "aar:scout"], "skills": ["x"]},
          {"type": "assistant", "parent_tool_use_id": None, "message": {"id": "m1", "usage": {"cache_creation_input_tokens": 700, "cache_read_input_tokens": 300, "input_tokens": 2, "output_tokens": 5},
           "content": [{"type": "tool_use", "id": "tu1", "name": "Agent", "input": {"subagent_type": "aar:scout"}}]}},
          {"type": "assistant", "parent_tool_use_id": "tu1", "message": {"id": "s1", "usage": {"input_tokens": 10, "output_tokens": 20}, "content": []}},
          {"type": "user", "parent_tool_use_id": None, "message": {"content": [{"type": "tool_result", "tool_use_id": "tu1", "content": [{"type": "text", "text": "x" * 80}]}]}}, res]
    print("\n".join(json.dumps(e) for e in ev)); sys.exit(0)
print(json.dumps(res))
'''


class T(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        os.makedirs(self.d + "/bin")
        p = self.d + "/bin/claude"
        open(p, "w").write(FAKE); os.chmod(p, 0o755)
        self.env = {**os.environ, "PATH": self.d + "/bin:" + os.environ["PATH"], "FAKE_DIR": self.d, "TMPDIR": self.d, "AAR_HOME": self.d + "/rt", "AAR_OFF": "1", "AAR_PLUGIN_CACHE": run.plugin_root()}  # hermetic: not the installed cache
        self.out = self.d + "/res"

    def go(self, *args, **env):
        return subprocess.run([sys.executable, os.path.join(B, "run.py"), "--task", "md-small", "--out-dir", self.out, "--floor-usd", "0", "--seed", "1", *args],
                              env={**self.env, **env}, capture_output=True, text=True, timeout=60)

    def recs(self):
        fs = sorted(os.listdir(self.out)) if os.path.isdir(self.out) else []  # ledgers are <ts>.jsonl: name order = run order
        rows = [json.loads(l) for f in fs if f.endswith('.jsonl') for l in open(os.path.join(self.out, f))]
        return [r for r in rows if "config" in r], [r for r in rows if r.get("type") == "stop"]

    def good(self):
        _, exp, _ = gen_md.build(json.load(open(B + "/fixtures/md-small/gen.json")))
        return "\n".join("%s:%d" % e for e in exp)

    def test_ok_and_fingerprint(self):
        r = self.go("--config", "A2", "--reps", "2", FAKE_RESULT=self.good())
        runs, stops = self.recs()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([x["check_pass"] for x in runs], [True, True])
        self.assertEqual(sorted(x["fingerprint"]["cache_condition"] for x in runs), ["cold", "warm"])
        fp = runs[0]["fingerprint"]
        self.assertEqual(fp["claude_version"], "9.9.9 (Fake)")
        self.assertEqual(len(fp["settings_sha256"]), 64)
        self.assertEqual(stops, [])
        self.assertEqual(len(fp["hook_sha256"]), 64)
        self.assertEqual(len(fp["plugin_hooks_sha256"]), 64)
        self.assertFalse(fp["plugin_cache_stale"])
        self.assertNotIn("AAR_OFF", open(self.d + "/argv.log").read())  # A2: sin AAR_OFF en argv (env se limpia)

    def test_stale_cache_flag(self):
        os.makedirs(self.d + "/cache")
        self.go("--config", "A2", "--reps", "1", FAKE_RESULT=self.good(), AAR_PLUGIN_CACHE=self.d + "/cache")
        runs, _ = self.recs()
        self.assertTrue(runs[0]["fingerprint"]["plugin_cache_stale"])
        self.assertIsNone(runs[0]["fingerprint"]["plugin_hooks_sha256"])

    def test_tmp_ignores_tmpdir(self):
        sys.path.insert(0, B)
        import run
        d = run.mktemp("rt-x-")
        try:
            self.assertTrue(d.startswith("/tmp/rt-x-"))
        finally:
            os.rmdir(d)

    def test_budget_exhausted(self):
        r = self.go("--config", "A2", "--reps", "5", "--max-usd", "0.5", FAKE_COST="0.3")
        runs, stops = self.recs()
        self.assertEqual((r.returncode, len(runs), stops[0]["reason"]), (1, 2, "budget_exhausted"))
        budgets = [json.loads(l)[json.loads(l).index("--max-budget-usd") + 1] for l in open(self.d + "/argv.log")]
        self.assertEqual(budgets, ["0.5000", "0.2000"])

    def test_validation_rejects_before_running(self):
        for args in (["--reps", "11"], ["--max-usd", "0"], ["--reps", "6", "--floor-usd", "0.2", "--max-usd", "1"]):
            r = self.go("--config", "A2", *args)
            self.assertEqual(r.returncode, 2, args)
        self.assertFalse(os.path.exists(self.d + "/argv.log"))

    def test_unknown_cost_stops(self):
        r = self.go("--config", "A2", "--reps", "3", FAKE_MODE="nocost")
        runs, stops = self.recs()
        self.assertEqual(len(runs), 1)
        self.assertIsNone(runs[0]["total_cost_usd"])
        self.assertEqual((runs[0]["error"], stops[0]["reason"]), ("cost_unknown", "cost_unknown"))

    def test_failed_run_stops(self):
        for mode, err in (("fail", "invalid_json"), ("failjson", "exit_code_3"), ("trunc", "invalid_json")):
            os.system("rm -rf %s" % self.out)
            self.go("--config", "A2", "--reps", "3", FAKE_MODE=mode)
            runs, _ = self.recs()
            self.assertEqual(len(runs), 1, mode)
            self.assertTrue(runs[0]["error"].startswith(err), (mode, runs[0]["error"]))

    def test_collector_error_stops(self):
        self.go("--config", "A2", "--reps", "3", FAKE_MODE="collector")
        runs, stops = self.recs()
        self.assertEqual(len(runs), 1)
        self.assertTrue(runs[0]["error"].startswith("collector_error"))
        self.assertEqual(runs[0]["total_cost_usd"], None)  # el costo no llego a registrarse: UNKNOWN, no 0

    def test_timeout_kills_child(self):
        self.go("--config", "A2", "--reps", "3", "--timeout", "1", FAKE_MODE="sleep")
        runs, stops = self.recs()
        self.assertEqual((len(runs), runs[0]["error"], stops[0]["reason"]), (1, "timeout", "timeout"))
        self.assertFalse(alive(int(open(self.d + "/pid").read())))

    def test_sigint_kills_child_and_exits_clean(self):
        p = subprocess.Popen([sys.executable, os.path.join(B, "run.py"), "--task", "md-small", "--out-dir", self.out, "--floor-usd", "0", "--config", "A2", "--reps", "3"],
                             env={**self.env, "FAKE_MODE": "hang"}, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        for _ in range(100):
            if os.path.exists(self.d + "/started"):
                break
            time.sleep(0.1)
        p.send_signal(signal.SIGINT)
        p.communicate(timeout=30)
        runs, stops = self.recs()
        self.assertEqual((p.returncode, len(runs), runs[0]["error"], stops[0]["reason"]), (130, 1, "interrupted", "interrupted"))
        self.assertFalse(alive(int(open(self.d + "/pid").read())))

    def test_a0_contaminated_when_rt_agents_observed(self):
        self.go("--config", "A0", FAKE_MODE="events")
        runs, _ = self.recs()
        r = runs[0]
        self.assertTrue(r["contaminated"])
        self.assertEqual((r["startup_tokens"], r["handoff_tokens_est"], r["subagents"]), (1002, 20, {}))
        self.assertEqual((r["handoff_mode"], r["handoff_chars"], r["total_processed"], r["telemetry_valid"]), ("sync", 80, 1007, True))
        self.assertTrue(os.path.exists(self.out + "/" + r["raw"]))  # stream crudo persistido
        self.assertEqual(r["fingerprint"]["agent_types_used"], ["aar:scout"])
        self.go("--config", "A2", FAKE_MODE="events")
        self.assertFalse(self.recs()[0][-1]["contaminated"])

    def test_telemetry_invalid_stops(self):
        for mode in ("nomodelusage",):
            self.go("--config", "A2", "--reps", "3", FAKE_MODE=mode)
            runs, stops = self.recs()
            self.assertEqual((len(runs), runs[0]["telemetry_valid"], stops[0]["reason"]), (1, False, "telemetry_invalid"))

    def test_async_sample(self):
        ev = run.parse_events(open(B + "/testdata/stream-sample.jsonl").read())
        r, _, _ = run.fields(ev, "haiku")
        self.assertTrue(r["telemetry_valid"], r["telemetry_errors"])
        self.assertEqual(r["total_processed"], 16 + 3360 + 38644 + 145390)  # modelUsage del ultimo result
        self.assertEqual(r["tokens_by_model"]["claude-haiku-5-5"]["cache_creation_1h"], 29827)
        self.assertEqual((r["handoff_mode"], r["subagents"]), ("async", {"aar:scout": {"total_tokens": 9299, "tool_uses": 2, "duration_ms": 7654}}))
        self.assertGreater(r["handoff_chars"], 400)  # texto real (handback_report), no el acuse
        self.assertGreater(r["ack_chars"], 0)
        self.assertEqual(r["handoff_tokens_est"], round(r["handoff_chars"] / 4))
        self.assertEqual(r["tool_calls"]["Agent"], 1)
        self.assertEqual(r["tool_calls"], {"Agent": 1, "Bash": 1})  # los 2 Bash del subagente no cuentan
        self.assertEqual((r["worker_tokens_src"], r["worker_tokens"]), ("subagent_usage", 9299))  # mismo modelo: se separa por usage del subagente
        self.assertLessEqual(r["startup_tokens"], r["peak_context_tokens"])
        self.assertIn(r["cache_first"]["observed"], ("cold", "warm"))
        ev2 = [e for e in ev if e.get("subtype") != "task_notification"]  # sin informe real: invalida
        r2 = run.fields(ev2, "haiku")[0]
        self.assertEqual((r2["handoff_mode"], r2["telemetry_valid"]), ("missing", False))

    def test_dry_run_families(self):
        for fam, n, needles in (("variants", 3, ['"enabledPlugins":{"aar@aar":false}', "AAR_OFF=1 ", '"aar@aar":true']),
                                ("md", 3, ["Hacé el discovery vos mismo", "Delegá el discovery a aar:scout"]),
                                ("cv", 3, ["--agents", "rt-bench-scout", "Voz caveman", "# caveman"])):
            r = self.go("--config", fam, "--dry-run", "--model", "sonnet", "--effort", "low")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout.count("   fingerprint:"), n)
            for s in needles:
                self.assertIn(s, r.stdout.replace('\\"', '"'), fam + s)
            self.assertIn('"sonnet"', r.stdout)
        self.assertFalse(os.path.exists(self.out))

    def test_cv_agents_differ(self):
        shas = {n: run.sha(run.agents_for(c)) for n, c in json.load(open(B + "/configs.json"))["configs"].items() if n.startswith("CV")}
        self.assertEqual(len(set(shas.values())), 3)


class Fixtures(unittest.TestCase):
    def fx(self, n):
        return os.path.join(B, "fixtures", n)

    def test_generation_deterministic_and_ground_truth(self):
        a, b = tempfile.mkdtemp(), tempfile.mkdtemp()
        for n, files, calls, decoys in (("md-small", 5, 1, 0), ("md-medium", 40, 3, 0), ("md-large", 300, 8, 1)):
            gen_md.gen(self.fx(n), a + "/" + n); gen_md.gen(self.fx(n), b + "/" + n)
            self.assertEqual(subprocess.run(["diff", "-r", a + "/" + n, b + "/" + n]).returncode, 0)
            self.assertEqual(sum(len(f) for _, _, f in os.walk(a + "/" + n)), files)
            _, exp, dec = gen_md.build(json.load(open(self.fx(n) + "/gen.json")))
            self.assertEqual((len(exp), len(dec)), (calls, decoys))
            for path, ln in exp:  # la linea indicada contiene realmente la llamada
                self.assertIn("pricing.resolve_tariff(", open(a + "/%s/%s" % (n, path)).read().split("\n")[ln - 1])
            for path, ln in dec:
                self.assertIn("pricing.resolve_tariffs(", open(a + "/%s/%s" % (n, path)).read().split("\n")[ln - 1])

    def test_check(self):
        _, exp, dec = gen_md.build(json.load(open(self.fx("md-large") + "/gen.json")))
        good = "\n".join("./%s:%d" % e for e in exp)
        self.assertTrue(gen_md.check(self.fx("md-large"), good)[0])
        self.assertFalse(gen_md.check(self.fx("md-large"), "\n".join("%s:%d" % e for e in exp[1:]))[0])  # falta uno
        self.assertFalse(gen_md.check(self.fx("md-large"), good + "\n%s:%d" % dec[0])[0])  # lista el decoy


def alive(pid):
    try:
        os.kill(pid, 0)
        return open("/proc/%d/stat" % pid).read().split()[2] != "Z"
    except OSError:
        return False


warnings.simplefilter("ignore", ResourceWarning)
unittest.main() if __name__ == "__main__" else None
