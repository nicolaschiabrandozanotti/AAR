import json, os, re, shutil, subprocess, sys, tempfile, unittest

B = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, B)
import freeze_p03

FAKE = r'''#!/usr/bin/env python3
import json, os, re, shutil, sys
a = sys.argv[1:]
if a == ["--version"]:
    print("9.9.9 (Fake)"); sys.exit(0)
d, mode = os.environ["FAKE_DIR"], os.environ.get("FAKE_MODE", "ok")
open(d + "/argv.log", "a").write(json.dumps(a) + "\n")
n = len(open(d + "/argv.log").read().splitlines())
cwd = os.getcwd()
prompt = a[a.index("-p") + 1]
rt_on = '"aar@aar":true' in a[a.index("--settings") + 1]
sid = "sess-%d" % n
fx = "impl-bugfix" if "ISSUE.md" in prompt else "impl-sdd"
if mode == "fail":
    print("boom"); sys.exit(3)
sol = os.environ["FAKE_BENCH"] + "/fixtures/" + fx + "/solution"
if mode != "nosolve":
    shutil.copytree(sol, cwd, dirs_exist_ok=True)
sess = os.environ["RT_IMPL_PROJECTS"] + "/" + re.sub(r"[^A-Za-z0-9]", "-", cwd) + "/" + sid
if rt_on or os.environ.get("FAKE_STATE_ALWAYS"):
    os.makedirs(sess + "/subagents", exist_ok=True)
    open(sess + "/subagents/agent-ax%d.meta.json" % n, "w").write(json.dumps({"agentType": "aar:scout", "model": "haiku", "spawnDepth": 1, "toolUseId": "tu2", "description": "find files", "finished": True}))
    open(sess + "/subagents/agent-ax%d.jsonl" % n, "w").write(json.dumps({"type": "assistant", "isSidechain": True, "message": {"id": "s1", "model": "claude-haiku-x", "usage": {"input_tokens": 3, "output_tokens": 20, "cache_read_input_tokens": 1000, "cache_creation_input_tokens": 50}, "content": [{"type": "tool_use", "id": "su1", "name": "Grep", "input": {}}]}}) + "\n")
    st = os.environ["AAR_HOME"] + "/state/" + sid
    os.makedirs(st, exist_ok=True)
    open(st + "/agents.jsonl", "w").write(json.dumps({"agent_id": "ax%d" % n, "agent_type": "aar:scout", "effort": "low"}) + "\n")
    open(st + "/canary.json", "w").write(json.dumps({"checks": {"handoff": {"status": "PASS"}}}))
    open(st + "/state.json", "w").write(json.dumps({"turns": 1}))
us = lambda i, o: {"input_tokens": i, "output_tokens": o, "cache_read_input_tokens": 30000, "cache_creation_input_tokens": 500}
ev = [{"type": "system", "subtype": "init", "session_id": sid, "model": "claude-opus-x", "agents": ["Explore"] + (["aar:scout"] if rt_on else []), "skills": []},
      {"type": "assistant", "message": {"id": "m1", "model": "claude-opus-x", "usage": us(5, 50), "content": [{"type": "tool_use", "id": "tu1", "name": "Read", "input": {}}]}},
      {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "tu1", "content": "x"}]}}]
if rt_on:
    ev += [{"type": "assistant", "message": {"id": "m2", "model": "claude-opus-x", "usage": us(5, 60), "content": [{"type": "tool_use", "id": "tu2", "name": "Agent", "input": {"subagent_type": "aar:scout", "description": "find files", "prompt": "SECRET LONG PROMPT"}}]}},
           {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "tu2", "content": "Async agent launched successfully."}]}},
           {"type": "system", "subtype": "task_started", "task_id": "ax%d" % n, "tool_use_id": "tu2", "subagent_type": "aar:scout", "spawn_depth": 1},
           {"type": "system", "subtype": "task_notification", "task_id": "ax%d" % n, "tool_use_id": "tu2", "usage": {"total_tokens": 1073}, "handback_report": {"text": "status: PASS"}}]
ev += [{"type": "assistant", "message": {"id": "m3", "model": "claude-opus-x", "usage": us(5, 90), "content": [{"type": "tool_use", "id": "tu3", "name": "Edit", "input": {}}]}}]
cost = float(os.environ.get("FAKE_COST", "0.5"))
res = {"type": "result", "subtype": "success", "session_id": sid, "result": "done", "is_error": False,
       "modelUsage": {"claude-opus-x": {"inputTokens": 15, "outputTokens": 200, "cacheReadInputTokens": 90000, "cacheCreationInputTokens": 1500, "costUSD": cost}}}
if mode != "nocost":
    res["total_cost_usd"] = cost
ev.append(res)
print("\n".join(json.dumps(e) for e in ev))
'''


class T(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="rt-t-impl-", dir="/tmp")
        self.addCleanup(shutil.rmtree, self.d, True)
        os.makedirs(self.d + "/bin")
        open(self.d + "/bin/claude", "w").write(FAKE)
        os.chmod(self.d + "/bin/claude", 0o755)
        for k in ("proj", "tasks", "out", "fake"):
            os.makedirs(os.path.join(self.d, k))

    def go(self, *args, bench=B, **env):
        e = {**os.environ, "PATH": self.d + "/bin:" + os.environ["PATH"], "FAKE_DIR": self.d + "/fake", "FAKE_BENCH": B,
             "RT_IMPL_PROJECTS": self.d + "/proj", "RT_IMPL_TASKS_ROOT": self.d + "/tasks", "AAR_PLUGIN_CACHE": os.environ.get("AAR_PLUGIN_CACHE", ""), **env}
        return subprocess.run([sys.executable, os.path.join(bench, "run_impl.py"), "--out-dir", self.d + "/out", "--seed", "3", *args],
                              capture_output=True, text=True, env=e)

    def recs(self):
        f = sorted(x for x in os.listdir(self.d + "/out") if x.endswith(".jsonl"))  # name order = run order
        rows = [json.loads(l) for x in f for l in open(os.path.join(self.d, "out", x))]
        return [r for r in rows if r["type"] == "run"], [r for r in rows if r["type"] == "stop"], [r for r in rows if r["type"] == "plan"]

    def argv(self):
        return [json.loads(l) for l in open(self.d + "/fake/argv.log")]

    def test_dry_run_plan_and_estimate_no_launch(self):
        r = self.go("--dry-run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("total   lo", r.stdout)
        self.assertIn("pair bugfix", r.stdout)
        self.assertIn("budget check", r.stdout)
        self.assertFalse(os.path.exists(self.d + "/fake/argv.log"))

    def test_full_batch_pairs_cleanup_and_raw(self):
        r = self.go()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        runs, stops, plan = self.recs()
        self.assertEqual([(x["fixture"], x["arm"]) for x in runs], [tuple(p) for p in plan[0]["order"]])
        self.assertEqual([x["fixture"] for x in runs], ["bugfix", "bugfix", "sdd", "sdd"])
        self.assertTrue(all(x["eval"]["success"] for x in runs), [x["eval"] for x in runs])
        self.assertEqual(stops, [])
        # identical prompt per fixture, no delegation suffix; only --settings and the remaining budget differ
        av = self.argv()
        for fx in ("bugfix", "sdd"):
            ps = {a[a.index("-p") + 1] for a, x in zip(av, runs) if x["fixture"] == fx}
            self.assertEqual(len(ps), 1)
        budgets = [float(a[a.index("--max-budget-usd") + 1]) for a in av]
        self.assertEqual(budgets, sorted(budgets, reverse=True))
        self.assertNotIn("--no-session-persistence", av[0])
        # A2 keeps transcripts/state; A0 has none and is not contaminated
        for x in runs:
            raw = os.path.join(self.d, "out", x["raw"])
            if x["arm"] == "A2":
                self.assertTrue(os.listdir(raw + "/subagents") and os.path.exists(raw + "/state/agents.jsonl"))
                self.assertEqual(x["metrics"]["agents"][0]["effort_observed"], "low")
                self.assertEqual(x["metrics"]["n_agents"], 1)
                self.assertEqual(x["metrics"]["handoffs"][0]["mode"], "async")
                self.assertNotIn("SECRET LONG PROMPT", json.dumps(x["metrics"]))
            else:
                self.assertFalse(os.path.exists(raw + "/state"))
                self.assertFalse(x["contaminated"])
                self.assertFalse(x["metrics"]["state"]["present"])
            self.assertTrue(os.path.exists(raw + "/eval.json") and os.path.exists(raw + "/stream.jsonl"))
            self.assertTrue(x["cleanup"]["tmp_deleted"])
        self.assertEqual(os.listdir(self.d + "/proj"), [])
        self.assertFalse([p for p in os.listdir("/tmp") if p.startswith("rt-bench-impl-")])

    def test_a0_with_state_is_contaminated(self):
        r = self.go("--fixtures", "bugfix", "--arms", "A0", FAKE_STATE_ALWAYS="1")
        runs, _, _ = self.recs()
        self.assertTrue(runs[0]["contaminated"], r.stdout)

    def test_budget_insufficient_for_pair_stops_before_launch(self):
        r = self.go("--max-usd", "3")
        self.assertEqual(r.returncode, 1)
        runs, stops, _ = self.recs()
        self.assertEqual(runs, [])
        self.assertEqual(stops[0]["reason"], "budget_insufficient_for_pair")
        self.assertFalse(os.path.exists(self.d + "/fake/argv.log"))

    def test_budget_checked_again_before_second_pair(self):
        r = self.go("--max-usd", "6", FAKE_COST="1.0")  # bugfix pair hi 5.2 fits; after 2.0 spent 4.0 < sdd pair hi 7.0
        runs, stops, _ = self.recs()
        self.assertEqual(len(runs), 2)
        self.assertEqual(stops[0]["reason"], "budget_insufficient_for_pair")

    def test_unknown_cost_stops_without_relaunch(self):
        r = self.go(FAKE_MODE="nocost")
        runs, stops, _ = self.recs()
        self.assertEqual(len(runs), 1)
        self.assertIsNone(runs[0]["total_cost_usd"])
        self.assertEqual(stops[0]["reason"], "cost_unknown")
        self.assertEqual(len(self.argv()), 1)
        self.assertEqual(r.returncode, 1)

    def test_failed_run_stops(self):
        self.go(FAKE_MODE="fail")
        runs, stops, _ = self.recs()
        self.assertEqual(len(runs), 1)
        self.assertEqual(stops[0]["reason"], "invalid_json")
        self.assertTrue(runs[0]["cleanup"]["tmp_deleted"])

    def test_unsolved_task_is_recorded_not_an_error(self):
        self.go("--fixtures", "bugfix", FAKE_MODE="nosolve")
        runs, stops, _ = self.recs()
        self.assertEqual(len(runs), 2)
        self.assertFalse(runs[0]["eval"]["success"])
        self.assertEqual(stops, [])

    def test_max_runs_rejects(self):
        r = self.go("--max-runs", "3")
        self.assertEqual(r.returncode, 2)

    def test_frozen_mismatch_aborts(self):
        c = self.d + "/benchcopy"
        shutil.copytree(B, c, ignore=shutil.ignore_patterns("results", "__pycache__"))
        with open(c + "/fixtures/impl-bugfix/hidden/test_hidden_bugfix.py", "a") as f:
            f.write("# tampered\n")
        r = self.go("--dry-run", bench=c)
        self.assertEqual(r.returncode, 3)
        self.assertIn("test_hidden_bugfix.py: changed", r.stderr)

    def test_frozen_detects_evaluator_edit_and_readme_section(self):
        c = self.d + "/benchcopy"
        shutil.copytree(B, c, ignore=shutil.ignore_patterns("results", "__pycache__"))
        self.assertEqual(freeze_p03.verify(c), [])
        open(c + "/eval_impl.py", "a").write("# edit\n")
        s = open(c + "/README.md").read()
        open(c + "/README.md", "w").write(s.replace("Orden por pares", "Orden por pares!"))
        self.assertEqual(sorted(x.split(":")[0] for x in freeze_p03.verify(c)), ["README.md#P03", "eval_impl.py"])


if __name__ == "__main__":
    unittest.main()
