import json, os, re, shutil, subprocess, sys, tempfile, unittest

B = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(B, "fixtures"))
import gen_mt, run_mt

FAKE = r'''#!/usr/bin/env python3
import json, os, re, sys, time
a = sys.argv[1:]
if a == ["--version"]:
    print("9.9.9 (Fake)"); sys.exit(0)
d, mode = os.environ["FAKE_DIR"], os.environ.get("FAKE_MODE", "ok")
log = d + "/argv.log"
n = len(open(log).read().splitlines()) if os.path.exists(log) else 0
open(log, "a").write(json.dumps(a) + "\n")
prompt = a[a.index("-p") + 1]
resume = a[a.index("--resume") + 1] if "--resume" in a else None
sid = resume or "sess-%d" % n
turn = 0 if not resume else int(open(d + "/turn_" + resume).read()) + 1
open(d + "/turn_" + sid, "w").write(str(turn))
enc = re.sub(r"[^A-Za-z0-9]", "-", os.getcwd())
os.makedirs(os.environ["RT_MT_PROJECTS"] + "/" + enc, exist_ok=True); open(os.environ["RT_MT_PROJECTS"] + "/" + enc + "/" + sid + ".jsonl", "w").write("x")
os.makedirs(os.environ["RT_MT_TASKS_ROOT"] + "/claude-1000/" + enc + "/tasks", exist_ok=True)
fail = int(os.environ.get("FAKE_FAIL_AT", "-1"))
if mode == "sleep" and turn == 1:
    time.sleep(60)
if turn == fail:
    print("boom"); sys.exit(3)
ans = open(os.environ["FAKE_ANSWERS"] + "/T%d.txt" % turn).read()
cost = float(os.environ.get("FAKE_COST", "0.1"))
ctx = 40000 + 3000 * turn
# result.total_cost_usd / modelUsage de un --resume son ACUMULADOS de la sesion (turnos 0..turn)
n1, ks = turn + 1, range(turn + 1)
mu = {"claude-opus-x": {"inputTokens": 5 * n1, "outputTokens": sum(100 + k for k in ks), "cacheReadInputTokens": sum(40000 + 3000 * k for k in ks), "cacheCreationInputTokens": 2000 * n1, "costUSD": cost * n1,
                        "contextWindow": 1000000}}
if mode == "nonmono" and turn == 2:
    mu["claude-opus-x"]["outputTokens"] = 1
ev = [{"type": "system", "subtype": "init", "session_id": sid, "model": "claude-opus-x", "agents": ["Explore", "aar:scout"], "skills": [],
       "plugins": [{"name": "easel", "source": "x"}], "mcp_servers": [{"name": "plugin:easel:easel", "status": "connected"}]}]
tool = lambda i, name, inp, **k: {"type": "assistant", "parent_tool_use_id": None, "session_id": sid, "message": {"id": "m%d" % i, "usage": {"input_tokens": 5, "cache_read_input_tokens": ctx - 500 * (3 - i), "cache_creation_input_tokens": 100, "output_tokens": 9},
                                  "content": [{"type": "tool_use", "id": "tu%d" % i, "name": name, "input": inp}]}}
if turn == 0 and "Deleg" in prompt:
    open(d + "/haiku_" + sid, "w").write("1")
if os.path.exists(d + "/haiku_" + sid):  # el modelo del subagente queda en el acumulado de la sesion
    mu["claude-haiku-x"] = {"inputTokens": 3, "outputTokens": 50, "cacheReadInputTokens": 5000, "cacheCreationInputTokens": 900, "costUSD": cost / 2, "contextWindow": 1000000}
if turn == 0 and "Deleg" in prompt:
    ev += [tool(1, "Agent", {"subagent_type": "aar:scout"}),
           {"type": "user", "parent_tool_use_id": None, "message": {"content": [{"type": "tool_result", "tool_use_id": "tu1", "content": [{"type": "text", "text": "Async agent launched successfully. agentId: a1"}]}]}},
           {"type": "system", "subtype": "task_notification", "tool_use_id": "tu1", "status": "completed", "usage": {"total_tokens": 5900, "tool_uses": 3, "duration_ms": 900}, "handback": "send", "handback_report": {"text": "R" * 400}}]
else:
    ev += [tool(1, "Grep", {"pattern": "x"}), {"type": "user", "parent_tool_use_id": None, "message": {"content": [{"type": "tool_result", "tool_use_id": "tu1", "content": "f.py:1:x" * 10}]}}]
ev.append({"type": "assistant", "parent_tool_use_id": None, "session_id": sid, "message": {"id": "m9", "usage": {"input_tokens": 5, "cache_read_input_tokens": ctx, "cache_creation_input_tokens": 100, "output_tokens": 9}, "content": []}})
res = {"type": "result", "subtype": "success", "session_id": sid, "result": ans, "total_cost_usd": sum(m["costUSD"] for m in mu.values()), "modelUsage": mu, "duration_ms": 1234, "num_turns": 3, "is_error": False}
if mode == "nocost": del res["total_cost_usd"]
if mode == "nomu": del res["modelUsage"]
print("\n".join(json.dumps(e) for e in ev + [res]))
'''


TURNS_S = json.load(open(B + "/fixtures/mt-s/turns.json"))["turns"]


class T(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        os.makedirs(self.d + "/bin"); os.makedirs(self.d + "/ans"); os.makedirs(self.d + "/proj"); os.makedirs(self.d + "/tasks")
        open(self.d + "/bin/claude", "w").write(FAKE); os.chmod(self.d + "/bin/claude", 0o755)
        self.env = {**os.environ, "PATH": self.d + "/bin:" + os.environ["PATH"], "FAKE_DIR": self.d, "FAKE_ANSWERS": self.d + "/ans", "AAR_HOME": self.d + "/rt",
                    "RT_MT_PROJECTS": self.d + "/proj", "RT_MT_TASKS_ROOT": self.d + "/tasks"}
        self.out = self.d + "/res"
        self.turns = json.load(open(B + "/fixtures/mt-s/turns.json"))["turns"]
        t = self.turns
        v = t[3]["truth"]["valid"][0]
        for i, ans in enumerate(["\n".join("%s | %s:%d | %s" % (e["name"], e["file"], e["line"], ", ".join(e["flags"])) for e in t[0]["truth"]["entrypoints"]),
                                 "prod.yaml fija %d%%, precedencia sobre base.yaml" % t[1]["truth"]["value"],
                                 "Dejan: %s. Riesgo de inconsistencia." % ", ".join(t[2]["truth"]["affected"]),
                                 "%s, funcion %s(): price_order respetando el tope" % (v["file"], v["func"])]):
            open(self.d + "/ans/T%d.txt" % i, "w").write(ans)

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def go(self, *args, **env):
        return subprocess.run([sys.executable, os.path.join(B, "run_mt.py"), "--out-dir", self.out, "--floor-usd", "0", "--seed", "7", *args],
                              env={**self.env, **env}, capture_output=True, text=True, timeout=120)

    def recs(self):
        rows = [json.loads(l) for f in sorted(os.listdir(self.out)) if f.endswith(".jsonl") for l in open(os.path.join(self.out, f))] if os.path.isdir(self.out) else []
        by = lambda t: [r for r in rows if r.get("type") == t]
        return by("turn"), by("run_end"), by("stop"), rows

    def argv(self):
        return [json.loads(l) for l in open(self.d + "/argv.log")] if os.path.exists(self.d + "/argv.log") else []

    def test_dry_run_plan(self):
        r = self.go("--dry-run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("plan: 6 corridas x 4 turnos", r.stdout)
        self.assertEqual(r.stdout.count("[run "), 6)
        cmds = [json.loads(l.split(" ", 3)[3]) for l in r.stdout.splitlines() if re.match(r"  T\d ", l)]
        self.assertEqual(len(cmds), 24)
        for i, c in enumerate(cmds):
            self.assertNotIn("--no-session-persistence", c)
            self.assertEqual(("--resume" in c), i % 4 != 0)
            self.assertEqual(c[c.index("--model") + 1:c.index("--model") + 4:2], ["opus", "medium"])
            self.assertEqual(c[c.index("--settings") + 1], '{"enabledPlugins":{"aar@aar":true}}')
            self.assertEqual(("sin subagentes" in c[2]) or ("aar:scout" in c[2]), i % 4 == 0)  # sufijo solo en T0
        self.assertEqual(sum("sin subagentes" in c[2] for c in cmds), 3)
        self.assertEqual(sum("aar:scout" in c[2] for c in cmds), 3)
        self.assertEqual([l.split()[1] for l in r.stdout.splitlines() if l.startswith("fixture")], ["mt-s:", "mt-m:", "mt-l:"])
        self.assertIn("min_read_bytes", r.stdout)
        self.assertEqual(self.argv(), [])  # dry-run no lanza claude

    def test_full_runs_resume_and_cleanup(self):
        r = self.go("--sizes", "s")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        turns, ends, stops, rows = self.recs()
        self.assertEqual((len(turns), len(ends), stops), (8, 2, []))
        self.assertEqual([t["semantic"] for t in turns], [True] * 8)
        self.assertTrue(all(t["strict"] for t in turns if t["turn"] == 0))
        for run_id in {t["run_id"] for t in turns}:
            ts = [t for t in turns if t["run_id"] == run_id]
            self.assertEqual([t["turn"] for t in ts], [0, 1, 2, 3])
            self.assertEqual([t["resumed_from"] for t in ts], [None] + [ts[0]["session_id"]] * 3)
            self.assertEqual(ts[3]["cost_cum"], 0.4 if ts[0]["arm"] == "MD-direct" else ts[3]["cost_cum"])
            self.assertEqual([t["context_growth"] for t in ts], [None, 3000, 3000, 3000])
            if ts[0]["arm"] == "MD-direct":  # acumulados de sesion del fake -> costo/tokens POR TURNO por delta
                self.assertEqual([round(t["total_cost_usd"], 6) for t in ts], [0.1] * 4)
                self.assertEqual([t["tokens_by_model"]["claude-opus-x"]["output"] for t in ts], [100, 101, 102, 103])
                self.assertEqual([round(t["cost_cum"], 6) for t in ts], [0.1, 0.2, 0.3, 0.4])
                self.assertEqual([round(t["cum_usage"]["cost"], 6) for t in ts], [0.1, 0.2, 0.3, 0.4])
            else:  # haiku solo gasta en T0: sus deltas posteriores son 0 y no inflan nada
                self.assertEqual([round(t["total_cost_usd"], 6) for t in ts], [0.15, 0.1, 0.1, 0.1])
                self.assertEqual([t["tokens_by_model"]["claude-haiku-x"]["output"] for t in ts], [50, 0, 0, 0])
            self.assertTrue(all(t["telemetry_valid"] for t in ts))
            self.assertEqual(ts[0]["arm"] in ("MD-direct", "MD-delegate"), True)
            self.assertTrue(ts[0]["treatment_ok"] and ts[0]["easel_loaded"] and "aar:scout" in ts[0]["rt_agents_visible"])
            self.assertTrue(os.path.exists(os.path.join(self.out, ts[0]["raw"])))
        mb = [t for t in turns if t["arm"] == "MD-delegate" and t["turn"] == 0][0]
        self.assertEqual((mb["agent_calls"], mb["handoff_mode"], mb["handoff_chars"], mb["worker_tokens"] > 0), (1, "async", 400, True))
        self.assertGreater(mb["ack_chars"], 0)
        t1 = [t for t in turns if t["turn"] == 1][0]
        self.assertEqual(t1["additional_discovery"], {"Grep": 1})
        self.assertGreater(t1["tool_result_bytes"], 0)
        for e in ends:  # limpieza: tmp, projects/<dir> y tasks
            c = e["cleanup"]
            self.assertTrue(c["tmp_deleted"] and len(c["project_dirs_deleted"]) == 1 and len(c["task_dirs_deleted"]) == 1, c)
            self.assertFalse(os.path.exists(c["tmp"]))
        self.assertEqual(os.listdir(self.d + "/proj"), [])
        self.assertEqual(os.listdir(self.d + "/tasks/claude-1000"), [])
        a = self.argv()
        self.assertEqual(len(a), 8)
        for i in (1, 2, 3, 5, 6, 7):
            self.assertEqual(a[i][a[i].index("--resume") + 1], "sess-%d" % (0 if i < 4 else 4))
        budgets = [float(c[c.index("--max-budget-usd") + 1]) for c in a[:4]]
        self.assertEqual(budgets, sorted(budgets, reverse=True))  # presupuesto restante decrece entre turnos

    def test_budget_exhausted_mid_run_cleans_up(self):
        r = self.go("--sizes", "s", "--max-usd", "0.28", FAKE_COST="0.1")
        turns, ends, stops, _ = self.recs()
        self.assertEqual((r.returncode, len(turns), stops[0]["reason"]), (1, 3, "budget_exhausted"))
        self.assertEqual(len(self.argv()), 3)  # nunca se relanza
        self.assertTrue(all(e["cleanup"]["tmp_deleted"] for e in ends))
        self.assertEqual(os.listdir(self.d + "/proj"), [])

    def test_nonmonotonic_cumulative_is_invalid_telemetry(self):
        self.go("--sizes", "s", FAKE_MODE="nonmono")
        turns, _, stops, _ = self.recs()
        self.assertEqual((len(turns), stops[0]["reason"]), (3, "telemetry_invalid"))
        self.assertIn("cumulative_not_monotonic", turns[2]["error"])

    def test_turn_metrics_deltas_from_real_cumulative_values(self):
        t = TURNS_S
        res = lambda cost, out, cr: {"type": "result", "session_id": "S", "result": "x", "total_cost_usd": cost, "duration_ms": 1, "num_turns": 1, "is_error": False,
                                     "modelUsage": {"claude-opus-5-5": {"inputTokens": 8, "outputTokens": out, "cacheReadInputTokens": cr, "cacheCreationInputTokens": 40000, "costUSD": cost, "contextWindow": 1000000}}}
        init = {"type": "system", "subtype": "init", "session_id": "S", "model": "claude-opus-5-5", "agents": []}
        m0 = run_mt.turn_metrics([init, res(0.4072, 2663, 140902)], "opus", t[0], 0, "", None)[0]
        m1 = run_mt.turn_metrics([init, res(0.4556, 3711, 193334)], "opus", t[1], 1, "", None, m0["cum_usage"])[0]
        self.assertEqual((round(m0["total_cost_usd"], 4), round(m1["total_cost_usd"], 4), round(m1["cost_from_modelUsage"], 4)), (0.4072, 0.0484, 0.0484))
        self.assertEqual((m1["tokens_by_model"]["claude-opus-5-5"]["output"], m1["total_processed"], m1["telemetry_valid"]), (1048, 1048 + 52432, True))
        self.assertEqual(m1["cum_usage"]["cost"], 0.4556)
        bad = run_mt.turn_metrics([init, res(0.40, 2000, 140902)], "opus", t[1], 1, "", None, m0["cum_usage"])[0]
        self.assertFalse(bad["telemetry_valid"])
        self.assertIn("cumulative_not_monotonic", bad["telemetry_errors"])
        self.assertIn("missing_prev_cumulative", run_mt.turn_metrics([init, res(0.4556, 3711, 193334)], "opus", t[1], 1, "", None)[0]["telemetry_errors"])

    def test_unknown_cost_stops_batch(self):
        self.go("--sizes", "s", FAKE_MODE="nocost")
        turns, ends, stops, _ = self.recs()
        self.assertEqual((len(turns), stops[0]["reason"], turns[0]["error"], len(self.argv())), (1, "cost_unknown", "cost_unknown", 1))
        self.assertIsNone(turns[0]["cost_cum"])

    def test_invalid_telemetry_stops(self):
        self.go("--sizes", "s", FAKE_MODE="nomu")
        turns, _, stops, _ = self.recs()
        self.assertEqual((len(turns), stops[0]["reason"]), (1, "telemetry_invalid"))

    def test_failed_turn_cuts_run_and_batch(self):
        self.go("--sizes", "s", FAKE_FAIL_AT="2")
        turns, ends, stops, _ = self.recs()
        self.assertEqual([t["turn"] for t in turns], [0, 1, 2])
        self.assertTrue(turns[2]["error"].startswith("invalid_json"))
        self.assertEqual((len(ends), stops[0]["reason"], len(self.argv())), (1, "invalid_json", 3))
        self.assertTrue(ends[0]["cleanup"]["tmp_deleted"])

    def test_timeout_stops(self):
        self.go("--sizes", "s", "--timeout", "2", FAKE_MODE="sleep")
        turns, ends, stops, _ = self.recs()
        self.assertEqual((len(turns), turns[1]["error"], stops[0]["reason"]), (2, "timeout", "timeout"))

    def test_validation_rejects_before_running(self):
        for args in (["--max-runs", "5"], ["--max-usd", "0"], ["--floor-usd", "3", "--max-usd", "10"]):
            r = self.go(*args)
            self.assertEqual(r.returncode, 2, args)
        self.assertEqual(self.argv(), [])

    def test_plan_order_by_seed_interleaves(self):
        p = run_mt.make_plan(["s", "m", "l"], ["MD-direct", "MD-delegate"], 2, 7)
        self.assertEqual([x[0] for x in p], list("ssssmmmmllll"))
        self.assertEqual(p, run_mt.make_plan(["s", "m", "l"], ["MD-direct", "MD-delegate"], 2, 7))
        for i in range(0, 12, 2):
            self.assertEqual({p[i][1], p[i + 1][1]}, {"MD-direct", "MD-delegate"})


if __name__ == "__main__":
    unittest.main()
