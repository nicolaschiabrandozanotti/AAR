#!/usr/bin/env python3
"""AAR 1.0 screening runner (frozen: see freeze_aar10.py and README '## AAR 1.0 screening'). n=1 per cell = exploratory.

python3 run_aar10.py --group live|orch|caveman [--dry-run] [--max-usd U] [--seed K] [--only id,id] [--timeout S] [--clear-halt]
Global caps live in results/aar10-ledger.json (gitignored): <= 8 USD accumulated, <= 13 runs (live 1, orch 6, caveman 6).
Any error (cost UNKNOWN, invalid telemetry, exit != 0, timeout, contamination, evaluator error, material defect) halts the ledger:
nothing is relaunched and no later invocation runs until the halt is cleared by hand (--clear-halt).
Exit: 0 ok, 1 stopped on error/defect, 2 bad args, 3 frozen files differ, 4 ledger cap/halt.
"""
import argparse, glob, importlib.util, json, os, random, re, shutil, signal, subprocess, sys, time

B = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [B, os.path.join(B, "fixtures")]
import aar10_check, eval_impl, freeze_aar10, freeze_p03, impl_metrics, run, run_impl, run_mt  # noqa: E402

CELLS = json.load(open(os.path.join(B, "aar10_cells.json")))
SETTINGS = run.jdump(CELLS["settings"])  # exactly: {"enabledPlugins":{"aar@aar":true,"rt@rt-local":false}}
EDIT_FIXTURES = ("impl-bugfix", "impl-sdd")


# ---------------------------------------------------------------- plan / estimate
def est(fx, model, effort):
    b, m = CELLS["estimate"]["base"][fx], CELLS["estimate"]["multiplier"]["%s/%s" % (model, effort)]
    return [round(x * y, 3) for x, y in zip(b, m)]


def live_est():
    ph = CELLS["estimate"]["live_phases"]
    return [round(sum(p[k] for p in ph.values()), 3) for k in range(3)]


def make_plan(group, seed):
    """-> list of run dicts. orch/caveman: per fixture the three cells in an order fixed by (seed, fixture)."""
    L = CELLS[group] if group != "live" else None
    if group == "live":
        c = CELLS["live"]
        return [{"id": "live:%s:%s-%s" % (c["fixture"], c["model"], c["effort"]), "group": "live", "fixture": c["fixture"], "model": c["model"],
                 "effort": c["effort"], "cell": "live", "est": live_est(), "scout_mode": None}]
    fxs = L["fixtures"] if group == "orch" else list(L["fixtures"])
    names = list(L["cells"])
    plan = []
    for (fx, cell) in run_impl.make_plan(fxs, names, seed):
        if group == "orch":
            m, e = L["cells"][cell]
            plan.append({"id": "orch:%s:%s" % (fx, cell), "group": group, "fixture": fx, "model": m, "effort": e, "cell": cell, "est": est(fx, m, e), "scout_mode": None})
        else:
            m, e = L["model"], L["effort"]
            plan.append({"id": "caveman:%s:%s" % (fx, cell), "group": group, "fixture": fx, "model": m, "effort": e, "cell": cell,
                         "est": est(fx, m, e), "scout_mode": L["cells"][cell]})
    return plan


def cell_config(item):
    return {"communication": {"modes": {CELLS["caveman"]["role"]: item["scout_mode"]}}} if item["scout_mode"] else {}


def prompts_for(item):
    """-> [(phase_id, kind, prompt, est)] read from the frozen files."""
    rd = lambda f: open(os.path.join(B, f)).read().strip()
    if item["group"] == "live":
        return [(p["id"], p["kind"], p.get("prompt") or rd(p["prompt_file"]), CELLS["estimate"]["live_phases"][p["id"]]) for p in CELLS["live"]["phases"]]
    if item["group"] == "orch":
        return [("p1", "task", rd("fixtures/%s/prompt.txt" % item["fixture"]), item["est"])]
    f = CELLS["caveman"]["fixtures"][item["fixture"]]
    txt = json.load(open(os.path.join(B, f["prompt_json"])))["turns"][f["turn"]]["prompt"] if "prompt_json" in f else rd(f["prompt_file"])
    return [("p1", "discovery", txt, item["est"])]


def build_cmd(prompt, item, sid, budget):
    """Same flags in every cell and as P03/A3: the user's native permission settings, no extra permission flags."""
    c = ["claude", "-p", prompt, "--model", item["model"], "--effort", item["effort"], "--output-format", "stream-json", "--verbose",
         "--include-hook-events", "--settings", SETTINGS]
    if sid:
        c += ["--resume", sid]
    return c + ["--max-budget-usd", "%.4f" % budget]


def inv_budget(left, hi, cum):
    """Per-invocation CLI cap. On --resume it is unknown whether the cap is per call or per session: add the session total so
    a resumed call is never refused for what was already spent (the ledger check after each phase is the real guard)."""
    return min(left, max(1.0, 3 * hi)) + cum


# ---------------------------------------------------------------- ledger
class Ledger:
    def __init__(self, path):
        self.path = path
        self.d = {"spent_usd": 0.0, "runs": {"live": 0, "orch": 0, "caveman": 0}, "halt": None, "entries": []}
        if os.path.exists(path):
            self.d.update(json.load(open(path)))
        self.caps = CELLS["caps"]

    def save(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        tmp = self.path + ".tmp"
        json.dump(self.d, open(tmp, "w"), indent=1, sort_keys=True)
        os.replace(tmp, self.path)

    @property
    def left(self):
        return self.caps["total_usd"] - self.d["spent_usd"]

    def total_runs(self):
        return sum(self.d["runs"].values())

    def refuse(self, group):
        """-> reason string if a new run of `group` must not start."""
        if self.d["halt"]:
            return "ledger halted: %s" % self.d["halt"]
        if self.d["runs"].get(group, 0) >= self.caps["runs"][group]:
            return "run cap for group %s reached (%d)" % (group, self.caps["runs"][group])
        if self.total_runs() >= self.caps["total_runs"]:
            return "total run cap reached (%d)" % self.caps["total_runs"]
        if self.left <= 0:
            return "global budget exhausted (%.4f of %.2f USD)" % (self.d["spent_usd"], self.caps["total_usd"])
        return None

    def start(self, group, run_id):
        self.d["runs"][group] = self.d["runs"].get(group, 0) + 1  # counted when launched, even if it fails
        self.d["entries"].append({"run_id": run_id, "group": group, "phases": [], "cost_usd": 0.0, "ts": time.strftime("%Y-%m-%dT%H:%M:%S")})
        self.save()

    def add(self, phase, cost, unknown=False):
        e = self.d["entries"][-1]
        e["phases"].append({"phase": phase, "cost_usd": cost, "unknown": unknown})
        e["cost_usd"] = round(e["cost_usd"] + (cost or 0), 6)
        self.d["spent_usd"] = round(self.d["spent_usd"] + (cost or 0), 6)
        self.save()

    def halt(self, why):
        self.d["halt"] = why
        self.save()


# ---------------------------------------------------------------- stream helpers
def child_env(rth):
    env = {**os.environ, "AAR_HOME": rth}
    env.pop("AAR_OFF", None)
    removed = [k for k in ("ANTHROPIC_API_KEY",) if env.pop(k, None) is not None]  # subscription auth only
    return env, removed


def init_check(ev):
    i = next((e for e in ev if e.get("type") == "system" and e.get("subtype") == "init"), {})
    ag = [a if isinstance(a, str) else str(a.get("name")) for a in (i.get("agents") or [])]
    pl = [x.get("name", "") if isinstance(x, dict) else str(x) for x in (i.get("plugins") or [])]
    return {"n_agents": len(ag), "aar_agents": sorted(a for a in ag if a.startswith("aar:")), "rt_agents": sorted(a for a in ag if a.startswith("rt:")),
            "rt_plugins": [p for p in pl if p == "rt" or p.startswith("rt@")], "aar_plugins": [p for p in pl if p == "aar" or p.startswith("aar@")]}


def sessionstart_bytes(ev):
    """Bytes injected by the SessionStart hook(s) according to the stream (hook_response output/stdout); None if the stream has none."""
    tot, seen = 0, False
    for e in ev:
        if e.get("type") == "system" and e.get("subtype") == "hook_response" and e.get("hook_event") == "SessionStart":
            seen = True
            tot += len((e.get("output") or e.get("stdout") or "").encode())
    return tot if seen else None


def ops_before_delegate(ev):
    """Orchestrator tool calls issued before the first Agent/Task/SendMessage; None if it never delegated."""
    n = 0
    for e in ev:
        if e.get("type") == "assistant" and not e.get("parent_tool_use_id"):
            for b in (e.get("message") or {}).get("content") or []:
                if isinstance(b, dict) and b.get("type") == "tool_use":
                    if b.get("name") in ("Agent", "Task", "SendMessage"):
                        return n
                    n += 1
    return None


def main_tool_uses(ev, *names):
    return [b for e in ev if e.get("type") == "assistant" and not e.get("parent_tool_use_id") for b in (e.get("message") or {}).get("content") or []
            if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("name") in names]


def handoff_text(ev, types=("aar:scout",)):
    """Concatenated real reports of the Agent calls of `types` (task_notification handback or sync tool_result); None if none."""
    ids = {b["id"] for b in main_tool_uses(ev, "Agent", "Task") if (b.get("input") or {}).get("subagent_type") in types}
    out = []
    for e in ev:
        if e.get("type") == "system" and e.get("subtype") == "task_notification" and e.get("tool_use_id") in ids and isinstance(e.get("handback_report"), dict):
            out.append(e["handback_report"].get("text") or "")
        elif e.get("type") == "user" and not e.get("parent_tool_use_id") and isinstance((e.get("message") or {}).get("content"), list):
            for b in e["message"]["content"]:
                if isinstance(b, dict) and b.get("type") == "tool_result" and b.get("tool_use_id") in ids:
                    t = str(run._text(b.get("content")))
                    if not t.lstrip().startswith(("Async agent launched", "This agent's report was delivered")):
                        out.append(t)
    return "\n".join(out) if out else None


def resumed_ids(ev):
    return sorted(set(re.findall(r'resumedAgentId\\*"?\s*:\s*\\*"?([\w-]+)', json.dumps([e for e in ev if e.get("type") == "user"]))))


def delta_ev(ev, prev_cum):
    """The result of `--resume` carries session-cumulative cost/modelUsage: replace them by the delta against the previous phase."""
    li = next(i for i in range(len(ev) - 1, -1, -1) if ev[i].get("type") == "result" or "total_cost_usd" in ev[i])
    cum = run_mt.cum_usage(ev[li])
    dlt, derr = run_mt.delta_usage(cum, prev_cum)
    mu = ev[li].get("modelUsage") or {}
    r = {**ev[li], "total_cost_usd": dlt["cost"], "modelUsage": {m: {**mu.get(m, {}), **d} for m, d in dlt["mu"].items()}}
    return ev[:li] + [r] + ev[li + 1:], cum, derr


# ---------------------------------------------------------------- state / transcripts
def rj(p, d=None):
    try:
        return json.load(open(p))
    except (OSError, ValueError):
        return d


def read_state(rth, sids):
    """State of the most recent session id that has a state dir: canary, events, state.json (+ agents rows)."""
    for sid in reversed(sids):
        d = os.path.join(rth, "state", sid)
        if os.path.isdir(d):
            st = impl_metrics.load_state(d)
            return {"sid": sid, "dir": d, "present": True, "canary": {k: {"status": v.get("status"), "detail": v.get("detail")} for k, v in
                                                                         ((st.get("canary") or {}).get("checks") or {}).items()},
                    "events": rj(os.path.join(d, "events.json"), {}), "state": st.get("state") or {}, "agents": st.get("agents", []), "full": st}
    return {"sid": None, "dir": None, "present": False, "canary": {}, "events": {}, "state": {}, "agents": [], "full": {"present": False}}


def transcripts(projs):
    """agent_id -> {lines, bytes, path} over every session dir of the run's project dir(s)."""
    out = {}
    for p in projs:
        for f in glob.glob(os.path.join(p, "*", "subagents", "agent-*.jsonl")):
            aid = os.path.basename(f)[len("agent-"):-len(".jsonl")]
            n = sum(1 for _ in open(f, errors="replace"))
            if aid not in out or os.path.getsize(f) > out[aid]["bytes"]:
                out[aid] = {"lines": n, "bytes": os.path.getsize(f), "path": f}
    return out


def load_subs(projs):
    subs = {}
    for p in projs:
        for d in glob.glob(os.path.join(p, "*", "subagents")):
            for s in impl_metrics.load_subagents(d):
                if s["agent_id"] not in subs or len(s["entries"]) > len(subs[s["agent_id"]]["entries"]):
                    subs[s["agent_id"]] = s
    return list(subs.values())


def sub_denies(subs):
    """Tool errors inside subagent transcripts that look like a permission/enforcement deny of an edit or shell write."""
    hits = []
    for s in subs:
        res = impl_metrics.actor_results(s["entries"])
        uses = {t["id"]: t for m in impl_metrics.actor_msgs(s["entries"]) for t in m["tools"]}
        for tid, r in res.items():
            t = uses.get(tid)
            if r["error"] and t and (t["name"] in impl_metrics.WRITE_TOOLS or t["name"] == "Bash") and aar10_check.DENY.search(r["text"]):
                hits.append({"agent_id": s["agent_id"], "tool": t["name"], "text": r["text"][:160]})
    return hits


def scout_stats(metrics, subs):
    out = []
    for a in metrics["agents"]:
        if a.get("agent_type") != "aar:scout":
            continue
        s = next((x for x in subs if x["agent_id"] == a["agent_id"]), None)
        msgs = impl_metrics.actor_msgs(s["entries"]) if s else []
        first = impl_metrics.utokens(msgs[0]["usage"])["processed"] if msgs else None
        out.append({"agent_id": a["agent_id"], "startup_first_usage_tokens": first, "total_tokens": (a.get("tokens") or {}).get("processed"),
                    "messages": a.get("messages"), "model": a.get("model")})
    return out


# ---------------------------------------------------------------- one invocation
def invoke(a, ctx, pid, prompt, hi):
    item, rth = ctx["item"], ctx["rth"]
    left = min(a.max_usd - ctx["spent_inv"], ctx["led"].left)
    prec = {"type": "phase", "run_id": ctx["run_id"], "phase": pid, "resumed_from": ctx["sid"]}
    cmd = build_cmd(prompt, item, ctx["sid"], inv_budget(left, hi, ctx["cum_cost"] if ctx["sid"] else 0))
    t0 = time.time()
    rc, so, err = run.run_child(cmd, ctx["repo"], ctx["env"], min(a.timeout, ctx["deadline"] - time.time()))
    prec.update({"exit_code": rc, "wall_s": round(time.time() - t0, 1), "max_budget_usd": float(cmd[-1])})
    os.makedirs(ctx["raw"], exist_ok=True)
    if so:
        open(os.path.join(ctx["raw"], "%s.stream.jsonl" % pid), "w").write(so)
    ev = None
    if not err:
        try:
            ev = run.parse_events(so)
        except ValueError as e:
            err = "invalid_json: %s" % e
    return prec, ev, err, so


def collect(a, ctx, prec, ev, kind):
    """Common per-phase metrics (cost delta, tokens, context, state, init/contamination). Returns the error string or None."""
    item = ctx["item"]
    ev2, cum, derr = delta_ev(ev, ctx["prev_cum"])
    if ctx["sid"] and ctx["prev_cum"] is None:
        derr = ["missing_prev_cumulative"]
    fields, j, o = run.fields(ev2, item["model"])
    if derr:
        fields["telemetry_valid"], fields["telemetry_errors"] = False, fields["telemetry_errors"] + derr
    sid = run_impl.sid_of(ev) or ctx["sid"]
    if sid and sid not in ctx["sids"]:
        ctx["sids"].append(sid)
    projs = run_impl.find_session(sid, ctx["repo"])[1]
    ctx["projs"] = sorted(set(ctx["projs"]) | set(projs))
    subs = load_subs(ctx["projs"])
    stt = read_state(ctx["rth"], ctx["sids"])
    m = impl_metrics.analyze(ev2, subs, stt["full"])
    cost = fields["total_cost_usd"]
    cost = cost if isinstance(cost, (int, float)) and not isinstance(cost, bool) else None
    ic = init_check(ev)
    prec.update({
        "kind": kind, "session_id": sid, "total_cost_usd": cost, "cum_cost_usd": cum["cost"], "telemetry_valid": fields["telemetry_valid"],
        "telemetry_errors": fields["telemetry_errors"], "duration_ms": fields["duration_ms"], "num_turns": fields["num_turns"],
        "tokens_by_model": fields["tokens_by_model"], "total_processed": fields["total_processed"], "orchestrator_tokens": fields["orchestrator_tokens"],
        "worker_tokens": fields["worker_tokens"], "metrics": m, "init": ic, "sessionstart_bytes": sessionstart_bytes(ev),
        "orchestrator_context": m["orchestrator_context"], "startup_tokens": fields["startup_tokens"], "ops_before_delegate": ops_before_delegate(ev),
        "agent_calls": len(main_tool_uses(ev, "Agent", "Task")), "sendmessage_calls": len(main_tool_uses(ev, "SendMessage")),
        "state": {k: stt[k] for k in ("sid", "present", "canary", "events")}, "state_json": {k: stt["state"].get(k) for k in
                                                                                           ("turns", "compactions", "reports", "resumed", "agent_status", "edit_blocks", "sentinel")},
        "answer_chars": len(str(j.get("result", ""))), "ts": time.strftime("%Y-%m-%dT%H:%M:%S")})
    ctx["answer"], ctx["ev"], ctx["subs"], ctx["stt"] = str(j.get("result", "")), ev, subs, stt
    ctx["sid"], ctx["prev_cum"] = sid, cum
    ctx["cum_cost"] = cum["cost"] or ctx["cum_cost"]
    ctx["transcripts"] = transcripts(ctx["projs"])
    prec["transcripts"] = {k: {"lines": v["lines"], "bytes": v["bytes"]} for k, v in ctx["transcripts"].items()}
    err = None
    if cost is None:
        err = "cost_unknown"
    elif not fields["telemetry_valid"]:
        err = "telemetry_invalid: " + ",".join(fields["telemetry_errors"])
    elif prec["exit_code"] != 0:
        err = "exit_code_%s" % prec["exit_code"]
    elif j.get("is_error"):
        err = "result_is_error"
    return err


def common_defects(prec, first):
    d = []
    ic = prec["init"]
    if ic["rt_agents"] or ic["rt_plugins"]:
        d.append("contaminated: legacy rt plugin active (%s)" % ",".join(ic["rt_agents"][:3] + ic["rt_plugins"]))
    elif not ic["aar_agents"]:
        d.append("plugin_not_loaded: no aar:* agents in the init event")
    if first and not prec["state"]["present"]:
        d.append("hooks_not_running: no state dir in AAR_HOME")
    return d


# ---------------------------------------------------------------- group evaluation
def eval_impl_fixture(ctx, prec):
    fx_dir = os.path.join(B, "fixtures", ctx["item"]["fixture"])
    prec["eval"] = eval_impl.evaluate(fx_dir, ctx["repo"], ctx["root"])
    json.dump(prec["eval"], open(os.path.join(ctx["raw"], "%s.eval.json" % prec["phase"]), "w"), indent=1, sort_keys=True)
    open(os.path.join(ctx["raw"], "%s.result.patch" % prec["phase"]), "w").write(
        subprocess.run(["git", "diff", "HEAD"], cwd=ctx["repo"], capture_output=True, text=True).stdout)


def orch_metrics(prec, ctx):
    ev = prec["metrics"]["router"]
    prec["orch"] = {"success": (prec.get("eval") or {}).get("success"), "routing": ev["agent_calls"], "direct_discovery_before_delegate": ev["any_direct_discovery_before_delegate"],
                    "ops_before_delegate": prec["ops_before_delegate"], "enforcement_blocks": (prec["state"]["events"] or {}).get("enforcement_blocks", 0),
                    "policy_violations": (prec["state"]["events"] or {}).get("policy_violations", 0), "context": prec["orchestrator_context"],
                    "tokens": prec["total_processed"], "cost_usd": prec["total_cost_usd"], "latency_s": prec["wall_s"]}


def caveman_metrics(prec, ctx):
    m, item = prec["metrics"], ctx["item"]
    scouts = scout_stats(m, ctx["subs"])
    hand = handoff_text(ctx["ev"])
    final = ctx["answer"]
    if item["fixture"] == "disc-logs":
        chk = aar10_check.check_disc(json.load(open(os.path.join(B, "fixtures/disc-logs/meta.json"))), final, hand)
    else:
        turn = json.load(open(os.path.join(B, "fixtures/mt-m/turns.json")))["turns"][0]
        chk = aar10_check.check_mt(turn, final, hand)
    hs = [h for h in m["handoffs"] if h["subagent_type"] == "aar:scout"]
    prec["caveman"] = {"scout_mode": item["scout_mode"], "delegated_to_scout": bool(scouts) or bool(hs), "scouts": scouts,
                       "scout_startup_tokens": scouts[0]["startup_first_usage_tokens"] if scouts else None,
                       "scout_tokens": sum(s["total_tokens"] or 0 for s in scouts) if scouts else None,
                       "handoff_chars": sum(h["report_chars"] or 0 for h in hs) if hs else None,
                       "handoff_tokens_est": round(sum(h["report_chars"] or 0 for h in hs) / 4) if hs else None,
                       "returned_context_tokens_final": prec["orchestrator_context"]["final"], "check": chk, "cost_usd": prec["total_cost_usd"], "latency_s": prec["wall_s"]}
    ctx["final_answer_path"] = os.path.join(ctx["raw"], "p1.answer.txt")
    open(ctx["final_answer_path"], "w").write(final)
    if hand is not None:
        open(os.path.join(ctx["raw"], "p1.handoff.txt"), "w").write(hand)


def live_phase(prec, ctx, pid):
    """Per-phase live checks. Returns (defects, notes)."""
    defects, stt = [], ctx["stt"]
    cn = prec["state"]["canary"]
    prec["canaries"] = {k: cn.get(k, {}).get("status") for k in ("handoff", "recall", "compaction", "recovery", "instruction")}
    ev_ = prec["state"]["events"] or {}
    prec["events_json"] = ev_
    if pid == "p1":
        ctx["impl_id"] = next((x["agent_id"] for x in prec["metrics"]["agents"] if x.get("agent_type") == "aar:implementer"), None)
        ctx["t1"], ctx["reports1"] = dict(ctx["transcripts"]), dict((prec["state_json"].get("reports") or {}))
        if not prec["eval"]["success"] and (ev_.get("enforcement_blocks") or not prec["agent_calls"] or sub_denies(ctx["subs"])):
            defects.append("fixture_failed_by_runtime: eval failed with enforcement blocks / no delegation / subagent deny (needs review)")
    d = sub_denies(ctx["subs"])
    if d:
        defects.append("subagent_edit_denied: %s" % json.dumps(d[:2]))
    if prec["canaries"]["handoff"] == "FAIL":
        defects.append("handoff_judged_on_ack: canary handoff FAIL (%s)" % cn["handoff"].get("detail"))
    if pid == "p2":
        iid, rs = ctx.get("impl_id"), resumed_ids(ctx["ev"])
        t1, t2 = ctx["t1"].get(iid), ctx["transcripts"].get(iid)
        off1, off2 = (ctx["reports1"] or {}).get(iid, 0), (prec["state_json"].get("reports") or {}).get(iid, 0)
        att = {"implementer_agent_id": iid, "sendmessage_calls": prec["sendmessage_calls"], "agent_calls": prec["agent_calls"], "resumedAgentId": rs,
               "reuse_observed": bool(rs), "same_agent": bool(rs) and set(rs) == {iid},
               "transcript_grew": bool(t1 and t2 and t2["bytes"] > t1["bytes"]), "transcript_bytes": [t1 and t1["bytes"], t2 and t2["bytes"]],
               "subagent_stop_offset": [off1, off2], "subagent_stop_judged_whole_transcript": bool(t2 and off2 == t2["bytes"]),
               "subagent_stop_advanced_once": bool(off2 > off1), "new_agent_ids": sorted(set(ctx["transcripts"]) - set(ctx["t1"])),
               "sendmessage_reuse": ev_.get("sendmessage_reuse", 0), "sendmessage_errors": ev_.get("sendmessage_errors", 0)}
        prec["attribution"] = att
        if iid is None:
            prec["note"] = "NOT_TESTABLE: no aar:implementer in phase 1"
        elif att["reuse_observed"] and not (att["same_agent"] and att["transcript_grew"] and att["subagent_stop_advanced_once"]):
            defects.append("attribution_wrong: %s" % json.dumps({k: att[k] for k in ("resumedAgentId", "same_agent", "transcript_grew", "subagent_stop_advanced_once")}))
        elif not att["reuse_observed"]:
            prec["note"] = "reuse_not_observed: orchestrator did not resume the implementer through SendMessage"
    if pid == "p3":
        bound = prec["metrics"]["compactions"]
        pre = (prec["state_json"].get("compactions") or 0) - (ctx.get("compactions_before") or 0)
        prec["compaction"] = {"compact_boundary_events": bound, "precompact_hook_runs": pre, "canary_compaction": prec["canaries"]["compaction"],
                              "status": "OBSERVED" if bound or pre > 0 else "NOT_SUPPORTED"}
    if pid == "p4":
        prec["recall_check"] = aar10_check.recall(prec["state_json"].get("sentinel"), ctx["answer"])
        prec["answer_head"] = ctx["answer"][:400]
    ctx["compactions_before"] = prec["state_json"].get("compactions") or 0
    return defects


# ---------------------------------------------------------------- one run
def run_item(a, item, led, ts, idx, version, fp_extra):
    root, rth = run.mktemp(run_impl.PREFIX), run.mktemp("rt-bench-home-")
    run_id = "%s-%s" % (ts, item["id"].replace(":", "-"))
    raw = os.path.join(a.out_dir, "raw", "aar10", run_id)
    ctx = {"item": item, "root": root, "rth": rth, "raw": raw, "run_id": run_id, "sid": None, "sids": [], "prev_cum": None, "cum_cost": 0.0, "spent_inv": a.spent,
           "led": led, "projs": [], "deadline": a.deadline, "repo": os.path.join(root, "repo")}
    rec = {"type": "run", "run_id": run_id, "id": item["id"], "group": item["group"], "cell": item["cell"], "fixture": item["fixture"], "model": item["model"],
           "effort": item["effort"], "scout_mode": item["scout_mode"], "run_index": idx, "estimate": item["est"], "phases": [], "defects": [], "error": None}
    led.start(item["group"], run_id)
    try:
        ctx["repo"] = run_impl.prepare(os.path.join(B, "fixtures", item["fixture"]), root)
        json.dump(cell_config(item), open(os.path.join(rth, "config.json"), "w"))
        ctx["env"], removed = child_env(rth)
        rec["api_key_removed_from_env"] = bool(removed)
        rec["fingerprint"] = {**fp_extra, "cell_config": cell_config(item), "settings": SETTINGS, "config_effective_scout_mode": item["scout_mode"] and effective_mode(item)}
        for k, (pid, kind, prompt, hi) in enumerate(prompts_for(item)):
            why = (("interrupted" if run.state["interrupted"] else None) or ("time_exhausted" if ctx["deadline"] - time.time() <= 0 else None)
                   or ("budget_exhausted" if min(a.max_usd - ctx["spent_inv"], led.left) <= 0 else None))
            if why:
                rec["error"] = why
                break
            prec, ev, err, so = invoke(a, ctx, pid, prompt, hi[2])
            if kind == "compact" and ev is None and err and err.startswith("invalid_json"):  # /compact not usable in -p: recorded, never simulated
                prec.update({"kind": kind, "compaction": {"status": "NOT_SUPPORTED", "detail": err, "stdout_head": (so or "")[:300]}, "total_cost_usd": None})
                led.add(pid, None, unknown=True)
                rec["phases"].append(prec)
                continue
            if ev is not None:
                try:
                    err = collect(a, ctx, prec, ev, kind) or err
                except Exception as e:
                    err = "collector_error: %s: %s" % (type(e).__name__, e)
            cost = prec.get("total_cost_usd")
            led.add(pid, cost, unknown=cost is None)
            ctx["spent_inv"] += cost or 0
            rec["phases"].append(prec)
            if "metrics" in prec and not err:
                try:
                    if item["fixture"] in EDIT_FIXTURES and kind in ("task", "sendmessage"):
                        eval_impl_fixture(ctx, prec)
                    if item["group"] == "orch":
                        orch_metrics(prec, ctx)
                    elif item["group"] == "caveman":
                        caveman_metrics(prec, ctx)
                    else:
                        rec["defects"] += live_phase(prec, ctx, pid)
                    rec["defects"] += common_defects(prec, k == 0)
                except Exception as e:
                    err = "eval_error: %s: %s" % (type(e).__name__, e)
            if led.d["spent_usd"] > led.caps["total_usd"] and not err:
                err = "ledger_exceeded"
            if err:
                rec["error"] = err
            print("%s %s cost=%s%s%s" % (item["id"], pid, cost, " ERROR " + err if err else "", " DEFECT " + "; ".join(rec["defects"]) if rec["defects"] else ""))
            if err or rec["defects"]:
                break
    except Exception as e:
        rec["error"] = "harness_error: %s: %s" % (type(e).__name__, e)
    finally:
        a.spent = ctx["spent_inv"]
        try:
            for s in ctx.get("subs") or []:
                for f in glob.glob(os.path.join(os.path.dirname(ctx["transcripts"][s["agent_id"]]["path"]), "agent-%s*" % s["agent_id"])):
                    os.makedirs(os.path.join(raw, "subagents"), exist_ok=True)
                    shutil.copy(f, os.path.join(raw, "subagents"))
            if os.path.isdir(os.path.join(rth, "state")):
                shutil.copytree(os.path.join(rth, "state"), os.path.join(raw, "state"), dirs_exist_ok=True, ignore=shutil.ignore_patterns(".lock"))
        except Exception as e:
            rec["raw_copy_error"] = "%s: %s" % (type(e).__name__, e)
        rec["raw"] = os.path.relpath(raw, a.out_dir) if os.path.isdir(raw) else None
        rec["total_cost_usd"] = round(sum(p.get("total_cost_usd") or 0 for p in rec["phases"]), 6)
        rec["cleanup"] = run_impl.cleanup(root, ctx["repo"], ctx["projs"] or run_impl.find_session(ctx["sid"], ctx["repo"])[1])
        shutil.rmtree(rth, ignore_errors=True)
    return rec


# ---------------------------------------------------------------- config validation with the INSTALLED plugin's own loader
def effective_mode(item):
    """What the installed plugin's aarlib.load_config() makes of this cell's config.json (never trust the file we wrote)."""
    d = run.mktemp("rt-bench-cfg-")
    old = os.environ.get("AAR_HOME")
    try:
        json.dump(cell_config(item), open(os.path.join(d, "config.json"), "w"))
        os.environ["AAR_HOME"] = d
        spec = importlib.util.spec_from_file_location("aar10_aarlib", os.path.join(run.plugin_cache(), "runtime", "aarlib.py"))
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        cfg, problems = m.load_config()
        if problems:
            sys.exit("abort: config of cell %s is invalid for the installed plugin: %s" % (item["id"], problems))
        return cfg["communication"]["modes"][CELLS["caveman"]["role"]]
    finally:
        os.environ.pop("AAR_HOME", None) if old is None else os.environ.__setitem__("AAR_HOME", old)
        shutil.rmtree(d, ignore_errors=True)


def fingerprint(item, version, cold):
    """run.fingerprint with the hashes taken from the INSTALLED plugin (the source tree may differ) + the frozen tree hash."""
    cache = run.plugin_cache()
    fp = run.fingerprint(item["id"], {"runtime": "on"}, item["model"], item["effort"], SETTINGS, None, cold, version)
    fp.update({"hook_sha256": run.sha_file(os.path.join(cache, "runtime", "aar_hook.py")), "policy_sha256": run.sha_file(os.path.join(cache, "runtime", "policy.md")),
               "plugin_cache": cache, "plugin_tree_sha256": freeze_aar10.tree_hash(cache), "plugin_cache_stale": "n/a (frozen cache is the reference)"})
    return fp


# ---------------------------------------------------------------- main
def print_plan(a, plan, seed, led, version):
    print("plan: group %s, %d runs, seed %d, max-usd %.2f (global ledger cap %.2f, spent %.4f, runs %s)" % (
        a.group, len(plan), seed, a.max_usd, CELLS["caps"]["total_usd"], led.d["spent_usd"], json.dumps(led.d["runs"], sort_keys=True)))
    print("settings: %s   (api key in env: %s -> removed from the child env if present)" % (SETTINGS, "yes" if os.environ.get("ANTHROPIC_API_KEY") else "no"))
    for i, it in enumerate(plan, 1):
        print("[%d/%d] %s  model=%s effort=%s scout_mode=%s  est lo/mid/hi=%s" % (i, len(plan), it["id"], it["model"], it["effort"], it["scout_mode"], it["est"]))
        print("   AAR_HOME=<tmp>/config.json = %s ; effective scout mode per installed aarlib: %s" % (json.dumps(cell_config(it)), effective_mode(it) if it["scout_mode"] else "n/a"))
        for k, (pid, kind, prompt, hi) in enumerate(prompts_for(it)):
            print("   %s %s est=%s %s" % (pid, kind, hi, json.dumps(build_cmd(prompt, it, "<SESSION_ID>" if k else None, inv_budget(min(a.max_usd, led.left), hi[2], 0)), ensure_ascii=False)))
        print("   fingerprint: " + json.dumps(fingerprint(it, version, i == 1), sort_keys=True))
    tot = [round(sum(p["est"][k] for p in plan), 2) for k in range(3)]
    print("estimate total (USD, ESTIMATE not measured): lo %.2f  mid %.2f  hi %.2f" % tuple(tot))
    left, ok = min(a.max_usd, led.left), True
    for it in plan:
        if left < it["est"][2]:
            print("  WOULD STOP before %s: remaining %.2f < hi estimate %.2f" % (it["id"], left, it["est"][2])); ok = False
            break
        left -= it["est"][1]
    print("  budget check (hi estimate of each run must fit the remaining budget; projection spends mid): %s" % ("OK" if ok else "INSUFFICIENT"))
    why = led.refuse(a.group)
    print("  ledger: %s" % ("would refuse: " + why if why else "OK to start"))


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--group", required=True, choices=("live", "orch", "caveman"))
    ap.add_argument("--max-usd", type=float, default=CELLS["caps"]["total_usd"], help="budget of THIS invocation (the global 8 USD ledger always applies too)")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--seed", type=int, default=CELLS["seed"])
    ap.add_argument("--only", help="comma-separated run ids to execute (e.g. after fixing the cause of a stop); caps still apply")
    ap.add_argument("--timeout", type=int, default=1200, help="per invocation, seconds")
    ap.add_argument("--max-minutes", type=float, default=90)
    ap.add_argument("--clear-halt", action="store_true", help="clear the ledger halt (human decision after reviewing the stop)")
    ap.add_argument("--out-dir", default=os.path.join(B, "results"))
    ap.add_argument("--ledger", help="default: <out-dir>/aar10-ledger.json")
    a = ap.parse_args(argv)
    bad = freeze_p03.verify(B) + freeze_aar10.verify(B)
    if bad:
        print("abort: frozen files do not match AAR10_FROZEN.json / P03_FROZEN.json:\n  " + "\n  ".join(bad), file=sys.stderr)
        return 3
    if a.max_usd <= 0 or a.timeout < 1 or a.max_minutes <= 0:
        print("rejected: invalid limits", file=sys.stderr)
        return 2
    plan = make_plan(a.group, a.seed)
    if a.only:
        want = a.only.split(",")
        unk = [w for w in want if w not in {p["id"] for p in plan}]
        if unk:
            print("unknown run id: %s (known: %s)" % (unk, [p["id"] for p in plan]), file=sys.stderr)
            return 2
        plan = [p for p in plan if p["id"] in want]
    led = Ledger(a.ledger or os.path.join(a.out_dir, "aar10-ledger.json"))
    if a.clear_halt:
        led.halt(None)
    version = run.claude_version()
    if a.dry_run:
        print_plan(a, plan, a.seed, led, version)
        return 0
    why = led.refuse(a.group)
    if why:
        print("abort: " + why, file=sys.stderr)
        return 4
    if run.plugin_cache() == run.plugin_root():
        print("abort: aar@aar is not installed in the plugin cache", file=sys.stderr)
        return 3
    os.makedirs(a.out_dir, exist_ok=True)
    ts = time.strftime("%Y%m%d-%H%M%S")
    out = open(os.path.join(a.out_dir, "aar10-%s-%s.jsonl" % (a.group, ts)), "a", buffering=1)
    emit = lambda r: (out.write(json.dumps(r) + "\n"), out.flush())
    emit({"type": "plan", "group": a.group, "seed": a.seed, "order": [p["id"] for p in plan], "max_usd": a.max_usd, "version": version,
          "ledger_before": {k: led.d[k] for k in ("spent_usd", "runs")}, "frozen": json.load(open(os.path.join(B, "fixtures", "AAR10_FROZEN.json")))["frozen_at"]})
    run.state["interrupted"] = False
    old = signal.signal(signal.SIGINT, run.on_sigint), signal.signal(signal.SIGTERM, run.on_sigint)
    a.spent, a.deadline, stop = 0.0, time.time() + a.max_minutes * 60, None
    for idx, item in enumerate(plan, 1):
        why = led.refuse(a.group)
        if why:
            stop = "ledger: " + why
            print("stopped: " + stop)
            break
        if min(a.max_usd - a.spent, led.left) < item["est"][2]:
            stop = "budget_insufficient_for_run"
            print("stopped: remaining %.2f < hi estimate %.2f for %s" % (min(a.max_usd - a.spent, led.left), item["est"][2], item["id"]))
            break
        rec = run_item(a, item, led, ts, idx, version, fingerprint(item, version, idx == 1))
        emit(rec)
        if rec["error"] or rec["defects"]:
            stop = (rec["error"] or rec["defects"][0]).split(":")[0] if rec["error"] else "material_defect:" + rec["defects"][0].split(":")[0]
            led.halt("%s in %s" % (stop, rec["run_id"]))
            break
    if stop:
        emit({"type": "stop", "reason": stop, "spent_usd_this_invocation": round(a.spent, 6), "ledger_spent_usd": led.d["spent_usd"]})
        print("stopped: %s (spent %.4f USD this invocation, ledger %.4f)" % (stop, a.spent, led.d["spent_usd"]))
    out.close()
    signal.signal(signal.SIGINT, old[0]); signal.signal(signal.SIGTERM, old[1])
    return 4 if stop and stop.startswith("ledger:") else 130 if stop == "interrupted" else 1 if stop else 0


if __name__ == "__main__":
    sys.exit(main())
