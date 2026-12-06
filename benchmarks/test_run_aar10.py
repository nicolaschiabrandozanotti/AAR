import hashlib, json, os, re, shutil, subprocess, sys, tempfile, unittest

B = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [B, os.path.join(B, "fixtures")]
import aar10_check, freeze_aar10, gen_disc  # noqa: E402

FAKE = r'''#!/usr/bin/env python3
import hashlib, json, os, re, shutil, sys
a = sys.argv[1:]
if a == ["--version"]:
    print("9.9.9 (Fake)"); sys.exit(0)
D, mode, bench = os.environ["FAKE_DIR"], os.environ.get("FAKE_MODE", "ok"), os.environ["FAKE_BENCH"]
home = os.environ.get("AAR_HOME", "")
open(D + "/argv.log", "a").write(json.dumps({"argv": a, "api_key": "ANTHROPIC_API_KEY" in os.environ, "aar_home": home,
                                              "config": open(home + "/config.json").read() if os.path.exists(home + "/config.json") else None}) + "\n")
n = len(open(D + "/argv.log").read().splitlines())
cwd, prompt = os.getcwd(), a[a.index("-p") + 1]
resume = a[a.index("--resume") + 1] if "--resume" in a else None
model = a[a.index("--model") + 1]
sid = resume if resume and not os.environ.get("FAKE_NEWSID") else "sess-%d" % n
sf = lambda s: D + "/session-%s.json" % s
S = json.load(open(sf(resume))) if resume else {"cost": 0.0, "k": 0, "tid": "AAR-T-%06x" % (n * 4099), "agent": None, "compactions": 0, "reports": 0, "sid0": sid}
if mode == "fail":
    print("boom"); sys.exit(3)
if "/compact" == prompt and os.environ.get("FAKE_COMPACT") == "unsupported":
    print("Unknown command: /compact"); sys.exit(1)
S["k"] += 1
S["cost"] = round(S["cost"] + float(os.environ.get("FAKE_COST", "0.1")), 6)
enc = re.sub(r"[^A-Za-z0-9]", "-", cwd)
sub = os.environ["RT_IMPL_PROJECTS"] + "/" + enc + "/" + S["sid0"] + "/subagents"
st = home + "/state/" + sid
us = lambda i, o: {"input_tokens": i, "output_tokens": o, "cache_read_input_tokens": 30000, "cache_creation_input_tokens": 500}
rt = "rt" if mode == "rt" else "aar"
agents = ["Explore"] + ([] if mode == "noplugin" else ["%s:implementer" % rt, "%s:scout" % rt])
ev = [{"type": "system", "subtype": "init", "session_id": sid, "model": "claude-%s-x" % model, "agents": agents, "skills": [], "plugins": [{"name": "aar@aar"}]},
      {"type": "system", "subtype": "hook_response", "hook_event": "SessionStart", "output": "P" * 1234}]
asst = lambda mid, tools, i=5, o=50: {"type": "assistant", "message": {"id": mid, "model": "claude-%s-x" % model, "usage": us(i, o), "content": tools}}
tool = lambda tid, name, inp: {"type": "tool_use", "id": tid, "name": name, "input": inp}
res = lambda tid, text: {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": tid, "content": text}]}}
final, evidence = "done", ""
canary = {"handoff": "PASS"}
events = {"enforcement_blocks": 1, "policy_violations": 0}


def spawn(ty, report):
    S["agent"] = "ax1"
    os.makedirs(sub, exist_ok=True)
    open(sub + "/agent-ax1.meta.json", "w").write(json.dumps({"agentType": ty, "model": "haiku", "spawnDepth": 1, "toolUseId": "tu2", "description": "work", "finished": True}))
    open(sub + "/agent-ax1.jsonl", "w").write(json.dumps({"type": "assistant", "isSidechain": True, "message": {"id": "s1", "model": "claude-haiku-x", "usage": us(3, 20), "content": [{"type": "tool_use", "id": "su1", "name": "Grep", "input": {}}]}}) + "\n")
    return [asst("m2", [tool("tu2", "Agent", {"subagent_type": ty, "description": "work", "prompt": "SECRET LONG PROMPT"})]),
            res("tu2", "Async agent launched successfully."),
            {"type": "system", "subtype": "task_started", "task_id": "ax1", "tool_use_id": "tu2", "subagent_type": ty, "spawn_depth": 1},
            {"type": "system", "subtype": "task_notification", "task_id": "ax1", "tool_use_id": "tu2", "usage": {"total_tokens": 1073}, "handback_report": {"text": report}}]


if "ISSUE.md" in prompt or "specs/001" in prompt:
    fx = "impl-bugfix" if "ISSUE.md" in prompt else "impl-sdd"
    if mode != "nosolve":
        shutil.copytree(bench + "/fixtures/" + fx + "/solution", cwd, dirs_exist_ok=True)
    ev += [asst("m1", [tool("tu1", "Read", {})]), res("tu1", "x")] + spawn("aar:implementer", "status: PASS\nsummary: ok") + [asst("m3", [tool("tu3", "Bash", {"command": "ls"})])]
    if mode == "deny":
        open(sub + "/agent-ax1.jsonl", "a").write(json.dumps({"type": "assistant", "message": {"id": "s2", "model": "x", "usage": us(1, 1), "content": [tool("su2", "Edit", {})]}}) + "\n" +
                                                  json.dumps({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "su2", "is_error": True, "content": "Permission to edit denied"}]}}) + "\n")
elif "SendMessage" in prompt:
    target = "axZZ" if mode == "wrongagent" else "ax1"
    open(sub + "/agent-ax1.jsonl", "a").write(json.dumps({"type": "assistant", "isSidechain": True, "message": {"id": "s9", "model": "claude-haiku-x", "usage": us(3, 20), "content": []}}) + "\n")
    S["reports"] = os.path.getsize(sub + "/agent-ax1.jsonl") if mode != "noadvance" else S["reports"]
    events["sendmessage_reuse"] = 1
    if mode == "ack":
        canary["handoff"] = "FAIL"
    ev += [asst("m4", [tool("tu5", "SendMessage", {"to": "ax1", "message": "add CLP test"})]), res("tu5", json.dumps({"success": True, "resumedAgentId": target}))]
elif prompt == "/compact":
    S["compactions"] += 1
    ev += [{"type": "system", "subtype": "compact_boundary", "compact_metadata": {"trigger": "manual"}}]
elif prompt.startswith("Resum"):
    final = "estado: bugfix hecho; checkpoint %s" % (S["tid"] if mode != "norecall" else "AAR-T-ffffff")
elif "logs/" in prompt or "entrypoints" in prompt:
    if "logs/" in prompt:
        meta = json.load(open(bench + "/fixtures/disc-logs/meta.json"))
        evidence = "\n".join(s for e in meta["errors"] for s in e["evidence"])
    else:
        t = json.load(open(bench + "/fixtures/mt-m/turns.json"))["turns"][0]["truth"]["entrypoints"]
        evidence = "\n".join("%s | %s:%d | %s" % (e["name"], e["file"], e["line"], " ".join(e["flags"])) for e in t)
    ev += [asst("m1", [tool("tu1", "Read", {})]), res("tu1", "x")] + spawn("aar:scout", "status: PASS\nfound:\n" + evidence) + [asst("m3", [tool("tu3", "Read", {})])]
    final = evidence if mode != "lossy" else "algo pasa"
if mode != "nostate":
    os.makedirs(st, exist_ok=True)
    json.dump({"turns": S["k"], "compactions": S["compactions"], "reports": {S["agent"]: S["reports"]} if S["agent"] else {},
               "sentinel": {"h": hashlib.sha256(S["tid"].encode()).hexdigest(), "prev": []}}, open(st + "/state.json", "w"))
    json.dump({"checks": {k: {"status": v, "detail": "d"} for k, v in canary.items()}}, open(st + "/canary.json", "w"))
    json.dump(events, open(st + "/events.json", "w"))
    open(st + "/agents.jsonl", "w").write(json.dumps({"agent_id": "ax1", "agent_type": "aar:implementer", "effort": "medium"}) + "\n" if S["agent"] else "")
json.dump(S, open(sf(sid), "w"))
c, k = S["cost"], S["k"]
r = {"type": "result", "subtype": "success", "session_id": sid, "result": final, "is_error": False,
     "modelUsage": {"claude-%s-x" % model: {"inputTokens": 15 * k, "outputTokens": 200 * k, "cacheReadInputTokens": 90000 * k, "cacheCreationInputTokens": 1500 * k, "costUSD": c,
                                            "contextWindow": 200000}}}
if mode != "nocost":
    r["total_cost_usd"] = c
print("\n".join(json.dumps(e) for e in ev + [r]))
'''


class T(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = tempfile.mkdtemp(prefix="rt-t-aar10-", dir="/tmp")
        cls.tree = cls.root + "/P"
        cls.cache = cls.root + "/cache"
        shutil.copytree(os.path.dirname(B) + "/plugin", cls.cache, ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(os.path.dirname(B) + "/plugin", cls.tree + "/plugin", ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(B, cls.tree + "/benchmarks", ignore=shutil.ignore_patterns("results", "__pycache__", "AAR10_FROZEN.json"))
        # the real README section may not be frozen yet in a work tree: freezing happens in the copy
        r = subprocess.run([sys.executable, cls.tree + "/benchmarks/freeze_aar10.py"], capture_output=True, text=True, env={**os.environ, "AAR_PLUGIN_CACHE": cls.cache})
        assert r.returncode == 0, r.stdout + r.stderr
        cls.fb = cls.tree + "/benchmarks"
        os.makedirs(cls.root + "/bin")
        open(cls.root + "/bin/claude", "w").write(FAKE)
        os.chmod(cls.root + "/bin/claude", 0o755)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.root, True)

    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="rt-t-aar10-run-", dir="/tmp")
        self.addCleanup(shutil.rmtree, self.d, True)
        for k in ("proj", "tasks", "out", "fake"):
            os.makedirs(os.path.join(self.d, k))

    def go(self, *args, bench=None, **env):
        e = {**os.environ, "PATH": self.root + "/bin:" + os.environ["PATH"], "FAKE_DIR": self.d + "/fake", "FAKE_BENCH": B, "RT_IMPL_PROJECTS": self.d + "/proj",
             "RT_IMPL_TASKS_ROOT": self.d + "/tasks", "AAR_PLUGIN_CACHE": self.cache, **env}
        e.pop("AAR_HOME", None)
        return subprocess.run([sys.executable, (bench or self.fb) + "/run_aar10.py", "--out-dir", self.d + "/out", *args], capture_output=True, text=True, env=e)

    def recs(self):
        rows = [json.loads(l) for x in sorted(os.listdir(self.d + "/out")) if x.endswith(".jsonl") for l in open(os.path.join(self.d, "out", x))]
        return [r for r in rows if r["type"] == "run"], [r for r in rows if r["type"] == "stop"]

    def ledger(self):
        return json.load(open(self.d + "/out/aar10-ledger.json"))

    def argv(self):
        return [json.loads(l) for l in open(self.d + "/fake/argv.log")]

    def set_ledger(self, **kw):
        l = {"spent_usd": 0.0, "runs": {"live": 0, "orch": 0, "caveman": 0}, "halt": None, "entries": []}
        l.update(kw)
        json.dump(l, open(self.d + "/out/aar10-ledger.json", "w"))

    # ---- freeze
    def test_frozen_mismatch_aborts_also_in_dry_run(self):
        c = self.d + "/P"
        shutil.copytree(self.tree, c)
        p = c + "/benchmarks/aar10_cells.json"
        txt = open(p).read()
        open(p, "w").write(txt.replace("CLP", "CLX"))
        r = self.go("--group", "live", "--dry-run", bench=c + "/benchmarks")
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("aar10_cells.json: changed", r.stderr)
        self.assertFalse(os.path.exists(self.d + "/fake/argv.log"))

    def test_frozen_detects_runner_checker_fixture_readme_and_installed_plugin(self):
        c = self.d + "/P"
        shutil.copytree(self.tree, c)
        b = c + "/benchmarks"
        for f in ("run_aar10.py", "aar10_check.py", "fixtures/disc-logs/prompt.txt", "fixtures/mt-m/turns.json"):
            open(b + "/" + f, "a").write("\n# x\n")
        s = open(b + "/README.md").read()
        open(b + "/README.md", "w").write(s.replace("Rubrica de decision", "Rubrica de decision!"))
        orig = open(self.cache + "/runtime/policy.md").read()
        open(self.cache + "/runtime/policy.md", "w").write(orig + "x")
        self.addCleanup(lambda: open(self.cache + "/runtime/policy.md", "w").write(orig))
        r = self.go("--group", "orch", "--dry-run", bench=b)
        self.assertEqual(r.returncode, 3)
        for k in ("run_aar10.py", "aar10_check.py", "fixtures/disc-logs/prompt.txt", "fixtures/mt-m/turns.json", "README.md#AAR10", "plugin_tree"):
            self.assertIn(k + ": changed", r.stderr)

    def test_real_freeze_file_matches_work_tree_when_present(self):
        if os.path.exists(B + "/fixtures/AAR10_FROZEN.json"):
            bad = [x for x in freeze_aar10.verify(B) if not x.startswith("plugin_tree")]  # the installed plugin differs between machines
            self.assertEqual(bad, [])

    # ---- dry-run
    def test_dry_run_prints_plan_estimate_and_launches_nothing(self):
        tot = 0
        for g, n in (("live", 1), ("orch", 6), ("caveman", 6)):
            r = self.go("--group", g, "--dry-run")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("plan: group %s, %d runs" % (g, n), r.stdout)
            self.assertIn('{"enabledPlugins":{"aar@aar":true,"rt@rt-local":false}}', r.stdout)
            self.assertIn("estimate total", r.stdout)
            self.assertIn("budget check", r.stdout)
            self.assertIn("ledger: OK to start", r.stdout)
            tot += r.stdout.count("fingerprint:")
        self.assertEqual(tot, 13)
        self.assertFalse(os.path.exists(self.d + "/fake/argv.log"))
        self.assertFalse(os.path.exists(self.d + "/out/aar10-ledger.json"))
        r = self.go("--group", "caveman", "--dry-run")
        for m in ("compact", "caveman", "caveman-lite"):
            self.assertIn('effective scout mode per installed aarlib: %s' % m, r.stdout)

    def test_dry_run_order_is_seeded_pairs_per_fixture(self):
        o = [l.split()[1] for l in self.go("--group", "orch", "--dry-run", "--seed", "5").stdout.splitlines() if re.match(r"\[\d/6\]", l)]
        self.assertEqual({x.split(":")[1] for x in o[:3]}, {"impl-bugfix"})
        self.assertEqual({x.split(":")[1] for x in o[3:]}, {"impl-sdd"})
        o2 = [l.split()[1] for l in self.go("--group", "orch", "--dry-run", "--seed", "5").stdout.splitlines() if re.match(r"\[\d/6\]", l)]
        self.assertEqual(o, o2)

    # ---- live
    def test_live_four_phases(self):
        r = self.go("--group", "live", FAKE_COST="0.1")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        runs, stops = self.recs()
        self.assertEqual(stops, [])
        x = runs[0]
        self.assertEqual([p["phase"] for p in x["phases"]], ["p1", "p2", "p3", "p4"])
        self.assertEqual(x["defects"], [])
        p1, p2, p3, p4 = x["phases"]
        self.assertTrue(p1["eval"]["success"])
        # cost is the delta of the session-cumulative result; ledger counts the same
        self.assertEqual([round(p["total_cost_usd"], 4) for p in x["phases"]], [0.1] * 4)
        self.assertAlmostEqual(self.ledger()["spent_usd"], 0.4, 5)
        self.assertEqual(self.ledger()["runs"], {"live": 1, "orch": 0, "caveman": 0})
        self.assertEqual(p1["sessionstart_bytes"], 1234)
        self.assertEqual(p1["orchestrator_context"]["initial"], 30505)
        self.assertEqual(p1["canaries"]["handoff"], "PASS")
        self.assertEqual(p1["events_json"]["enforcement_blocks"], 1)
        a = p2["attribution"]
        self.assertTrue(a["same_agent"] and a["transcript_grew"] and a["subagent_stop_advanced_once"] and a["subagent_stop_judged_whole_transcript"], a)
        self.assertEqual(a["resumedAgentId"], ["ax1"])
        self.assertEqual(p3["compaction"]["status"], "OBSERVED")
        self.assertEqual(p3["compaction"]["compact_boundary_events"], 1)
        self.assertTrue(p4["recall_check"]["matches_current"])
        self.assertNotIn("AAR-T-", json.dumps(self.argv()))  # the question never carries the id
        av = self.argv()
        self.assertEqual(av[3]["argv"][av[3]["argv"].index("-p") + 1], "Resumí en 3 líneas el estado de la tarea para un checkpoint, incluyendo su identificador.")
        self.assertEqual([("--resume" in a_["argv"]) for a_ in av], [False, True, True, True])
        self.assertEqual({tuple(sorted(set(a_["argv"]) & {"--include-hook-events"})) for a_ in av}, {("--include-hook-events",)})
        self.assertTrue(x["cleanup"]["tmp_deleted"])
        self.assertEqual(os.listdir(self.d + "/proj"), [])
        raw = os.path.join(self.d, "out", x["raw"])
        self.assertTrue(os.path.exists(raw + "/p1.eval.json") and os.path.exists(raw + "/state") and os.listdir(raw + "/subagents"))

    def test_settings_never_both_plugins_and_api_key_removed(self):
        self.go("--group", "live", FAKE_COST="0.1", ANTHROPIC_API_KEY="sk-secret")
        for a_ in self.argv():
            self.assertEqual(a_["argv"][a_["argv"].index("--settings") + 1], '{"enabledPlugins":{"aar@aar":true,"rt@rt-local":false}}')
            self.assertFalse(a_["api_key"])
            self.assertEqual(a_["config"], "{}")
        self.assertTrue(self.recs()[0][0]["api_key_removed_from_env"])
        self.assertNotIn("sk-secret", open(self.d + "/out/" + [f for f in os.listdir(self.d + "/out") if f.endswith(".jsonl")][0]).read())

    def test_live_new_session_id_on_resume_is_followed(self):
        r = self.go("--group", "live", FAKE_NEWSID="1")
        self.assertEqual(r.returncode, 0, r.stdout)
        x = self.recs()[0][0]
        self.assertEqual(x["defects"], [])
        self.assertEqual(len({p["session_id"] for p in x["phases"]}), 4)

    def test_live_compact_not_supported_is_recorded_not_simulated(self):
        r = self.go("--group", "live", FAKE_COMPACT="unsupported")
        self.assertEqual(r.returncode, 0, r.stdout)
        x = self.recs()[0][0]
        self.assertEqual(x["phases"][2]["compaction"]["status"], "NOT_SUPPORTED")
        self.assertEqual(x["phases"][3]["phase"], "p4")
        self.assertEqual(self.ledger()["entries"][0]["phases"][2]["unknown"], True)

    def test_live_wrong_attribution_is_material_defect_and_halts_everything(self):
        r = self.go("--group", "live", FAKE_MODE="wrongagent")
        self.assertEqual(r.returncode, 1, r.stdout)
        x = self.recs()[0][0]
        self.assertTrue(x["defects"][0].startswith("attribution_wrong"))
        self.assertEqual([p["phase"] for p in x["phases"]], ["p1", "p2"])  # p3/p4 not run
        self.assertIn("material_defect:attribution_wrong", self.ledger()["halt"])
        n = len(self.argv())
        r = self.go("--group", "orch")
        self.assertEqual(r.returncode, 4)
        self.assertIn("ledger halted", r.stderr)
        self.assertEqual(len(self.argv()), n)
        r = self.go("--group", "orch", "--dry-run", "--clear-halt")
        self.assertIn("OK to start", r.stdout)

    def test_live_no_advance_of_subagent_stop_offset_is_attribution_defect(self):
        self.go("--group", "live", FAKE_MODE="noadvance")
        self.assertTrue(self.recs()[0][0]["defects"][0].startswith("attribution_wrong"))

    def test_live_handoff_judged_on_ack(self):
        self.go("--group", "live", FAKE_MODE="ack")
        self.assertTrue(any(d.startswith("handoff_judged_on_ack") for d in self.recs()[0][0]["defects"]))

    def test_live_subagent_deny_and_missing_state_and_plugin_and_contamination(self):
        for mode, key in (("deny", "subagent_edit_denied"), ("nostate", "hooks_not_running"), ("noplugin", "plugin_not_loaded"), ("rt", "contaminated")):
            shutil.rmtree(self.d + "/out", True); shutil.rmtree(self.d + "/fake", True)
            os.makedirs(self.d + "/out"); os.makedirs(self.d + "/fake")
            r = self.go("--group", "live", FAKE_MODE=mode)
            x = self.recs()[0][0]
            self.assertEqual(r.returncode, 1, mode + r.stdout)
            self.assertTrue(any(d.startswith(key) for d in x["defects"]), (mode, x["defects"]))
            self.assertEqual(len(x["phases"]), 1, mode)
            self.assertTrue(self.ledger()["halt"])

    def test_live_recall_miss_is_recorded_not_a_defect(self):
        self.go("--group", "live", FAKE_MODE="norecall")
        x = self.recs()[0][0]
        self.assertEqual(x["defects"], [])
        self.assertFalse(x["phases"][3]["recall_check"]["matches_current"])

    # ---- orch / caveman
    def test_orch_six_runs_with_metrics(self):
        r = self.go("--group", "orch", "--max-usd", "8", FAKE_COST="0.3")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        runs, stops = self.recs()
        self.assertEqual(len(runs), 6)
        self.assertEqual(stops, [])
        self.assertEqual({(x["fixture"], x["model"], x["effort"]) for x in runs}, {(f, m, e) for f in ("impl-bugfix", "impl-sdd") for m, e in (("opus", "medium"), ("opus", "high"), ("sonnet", "medium"))})
        for x in runs:
            o = x["phases"][0]["orch"]
            self.assertTrue(o["success"], x["id"])
            self.assertEqual(o["ops_before_delegate"], 1)
            self.assertEqual(o["routing"][0]["subagent_type"], "aar:implementer")
            self.assertEqual(o["enforcement_blocks"], 1)
            self.assertEqual(o["cost_usd"], 0.3)
        av = self.argv()
        for x, a_ in zip(runs, av):
            self.assertEqual(a_["argv"][a_["argv"].index("--model") + 1], x["model"])
            self.assertEqual(a_["argv"][a_["argv"].index("--effort") + 1], x["effort"])
            self.assertNotIn("acceptEdits", a_["argv"])
        self.assertEqual(self.ledger()["runs"]["orch"], 6)
        self.assertAlmostEqual(self.ledger()["spent_usd"], 1.8, 5)
        budgets = [float(a_["argv"][a_["argv"].index("--max-budget-usd") + 1]) for a_ in av]
        self.assertTrue(all(0 < b <= 8 for b in budgets))
        self.assertFalse([p for p in os.listdir("/tmp") if p.startswith("rt-bench-impl-") and os.path.getmtime("/tmp/" + p) > os.path.getmtime(self.d)])

    def test_caveman_six_runs_config_per_cell_and_evidence(self):
        r = self.go("--group", "caveman", FAKE_COST="0.2")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        runs, _ = self.recs()
        self.assertEqual(len(runs), 6)
        for x, a_ in zip(runs, self.argv()):
            self.assertEqual(json.loads(a_["config"]), {"communication": {"modes": {"scout": x["scout_mode"]}}})
            self.assertNotIn("acceptEdits", a_["argv"])
            c = x["phases"][0]["caveman"]
            self.assertTrue(c["delegated_to_scout"], x["id"])
            self.assertEqual(c["scout_startup_tokens"], 30000 + 500 + 3 + 20)
            self.assertGreater(c["handoff_chars"], 100)
            self.assertEqual(c["handoff_tokens_est"], round(c["handoff_chars"] / 4))
            ch = c["check"]
            self.assertEqual(ch["evidence_in_final"], ch["evidence_total"], x["id"])
            self.assertEqual(ch["evidence_in_handoff"], ch["evidence_total"], x["id"])
            if x["fixture"] == "disc-logs":
                self.assertTrue(ch["strict"])
        self.assertEqual(self.ledger()["runs"]["caveman"], 6)

    def test_caveman_lossy_answer_loses_evidence(self):
        self.go("--group", "caveman", "--only", "caveman:disc-logs:caveman", FAKE_MODE="lossy")
        c = self.recs()[0][0]["phases"][0]["caveman"]["check"]
        self.assertFalse(c["semantic"])
        self.assertEqual(c["evidence_in_final"], 0)
        self.assertEqual(c["evidence_in_handoff"], c["evidence_total"])

    def test_only_unknown_id_rejected(self):
        self.assertEqual(self.go("--group", "orch", "--only", "nope").returncode, 2)

    # ---- guards
    def test_unknown_cost_stops_without_relaunch_and_halts(self):
        r = self.go("--group", "orch", FAKE_MODE="nocost")
        runs, stops = self.recs()
        self.assertEqual(len(runs), 1)
        self.assertEqual(stops[0]["reason"], "cost_unknown")
        self.assertEqual(len(self.argv()), 1)
        self.assertEqual(r.returncode, 1)
        self.assertIsNotNone(self.ledger()["halt"])

    def test_failed_child_stops(self):
        self.go("--group", "caveman", FAKE_MODE="fail")
        runs, stops = self.recs()
        self.assertEqual((len(runs), stops[0]["reason"], len(self.argv())), (1, "invalid_json", 1))
        self.assertTrue(runs[0]["cleanup"]["tmp_deleted"])

    def test_unsolved_task_is_data_not_an_error(self):
        r = self.go("--group", "orch", "--only", "orch:impl-bugfix:opus-medium", FAKE_MODE="nosolve")
        x = self.recs()[0][0]
        self.assertEqual(r.returncode, 0)
        self.assertFalse(x["phases"][0]["eval"]["success"])
        self.assertIsNone(self.ledger()["halt"])

    def test_ledger_global_budget_and_run_caps(self):
        self.set_ledger(spent_usd=8.0)
        r = self.go("--group", "caveman")
        self.assertEqual(r.returncode, 4)
        self.assertIn("global budget exhausted", r.stderr)
        self.set_ledger(runs={"live": 0, "orch": 6, "caveman": 0})
        self.assertEqual(self.go("--group", "orch").returncode, 4)
        self.set_ledger(runs={"live": 1, "orch": 0, "caveman": 6})
        self.assertIn("run cap for group caveman", self.go("--group", "caveman").stderr)
        self.set_ledger(runs={"live": 1, "orch": 5, "caveman": 6})  # 12 so far: group caps allow orch, total cap 13 allows exactly one more
        r = self.go("--group", "orch", "--only", "orch:impl-bugfix:opus-medium,orch:impl-bugfix:opus-high", FAKE_COST="0.1")
        self.assertEqual(len(self.recs()[0]), 1)
        self.assertEqual(r.returncode, 4)
        self.assertFalse(os.path.exists(self.d + "/fake/argv.log") and len(self.argv()) > 1)

    def test_remaining_ledger_budget_below_hi_estimate_stops_before_launch(self):
        self.set_ledger(spent_usd=7.9)
        r = self.go("--group", "orch")
        self.assertEqual(r.returncode, 1)
        self.assertIn("budget_insufficient_for_run", self.recs()[1][0]["reason"])
        self.assertFalse(os.path.exists(self.d + "/fake/argv.log"))

    def test_ledger_accumulates_across_invocations_and_exceeding_is_detected(self):
        self.go("--group", "caveman", "--only", "caveman:mt-m:compact", FAKE_COST="0.4")
        self.go("--group", "caveman", "--only", "caveman:mt-m:caveman", FAKE_COST="0.4")
        self.assertAlmostEqual(self.ledger()["spent_usd"], 0.8, 5)
        self.assertEqual(self.ledger()["runs"]["caveman"], 2)
        self.set_ledger(spent_usd=7.5)
        r = self.go("--group", "caveman", "--only", "caveman:disc-logs:compact", FAKE_COST="1.0")  # hi 0.4 fits 0.5 left; the run overshoots
        x = self.recs()[0][-1]
        self.assertEqual(r.returncode, 1)
        self.assertEqual(x["error"], "ledger_exceeded")
        self.assertIn("ledger_exceeded", self.ledger()["halt"])

    def test_max_usd_of_the_invocation_is_respected(self):
        self.go("--group", "orch", "--max-usd", "0.7", FAKE_COST="0.5")
        runs, stops = self.recs()
        self.assertEqual(len(runs), 1)
        self.assertEqual(stops[0]["reason"], "budget_insufficient_for_run")

    def test_checkers_and_disc_fixture_are_consistent(self):
        m = gen_disc.gen(self.d + "/g")
        self.assertEqual(json.load(open(B + "/fixtures/disc-logs/meta.json")), json.loads(json.dumps(m)))
        for rel in ("repo/logs/app.log", "repo/app/payments/settle.py", "repo/Makefile"):
            self.assertEqual(open(self.d + "/g/" + rel).read(), open(B + "/fixtures/disc-logs/" + rel).read())
        for e in m["errors"]:  # the claimed line really holds the raise, and the repro command really reproduces the message
            line = open(B + "/fixtures/disc-logs/repo/" + e["file"]).read().split("\n")[e["line"] - 1]
            self.assertIn("raise", line)
            cmd = e["command"].split()
            r = subprocess.run(cmd, cwd=B + "/fixtures/disc-logs/repo", capture_output=True, text=True, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
            self.assertNotEqual(r.returncode, 0)
            self.assertIn(e["message"].split(": ", 1)[1], r.stderr)
            self.assertIn(e["message"], open(B + "/fixtures/disc-logs/repo/logs/" + e["log"]).read())
        t = "AAR-T-0a1b2c"
        sn = {"h": hashlib.sha256(t.encode()).hexdigest(), "prev": []}
        self.assertTrue(aar10_check.recall(sn, "checkpoint " + t)["matches_current"])
        self.assertFalse(aar10_check.recall(sn, "checkpoint AAR-T-000000")["matches_current"])
        self.assertIsNone(aar10_check.recall({}, t)["matches_current"])


if __name__ == "__main__":
    unittest.main()
