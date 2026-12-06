#!/usr/bin/env python3
"""One-off smoke A3 (policy v3, runtime on) on the frozen impl-bugfix fixture. NOT a benchmark.
Phase 1: frozen prompt, single turn, frozen evaluator. Phase 2 (separate): controlled correction via --resume
asking to resume the SAME aar:implementer with SendMessage. Max USD 1 overall, no reruns."""
import glob, json, os, shutil, subprocess, sys, time
B = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, B)
import run, run_impl as ri, impl_metrics, eval_impl, freeze_p03

MAX_USD, P1_CAP = 1.0, 0.75
FIX = ("Corrección controlada: no lances un agente nuevo. Retomá al mismo aar:implementer que hizo el fix, con SendMessage a su "
       "agent id, y pedile que agregue un test para CLP (exponente 0) con descuento promocional, lo corra junto con la suite "
       "y te informe. Vos no edites código.")


def agent_files(sess):
    d = os.path.join(sess, "subagents") if sess else ""
    return {os.path.basename(p)[6:-6]: sum(1 for _ in open(p)) for p in glob.glob(os.path.join(d, "agent-*.jsonl"))}


def main():
    if freeze_p03.verify(B):
        print("abort: frozen mismatch"); return 3
    cfgs = json.load(open(os.path.join(B, "configs.json")))
    c = cfgs["configs"]["A2"]  # same launch settings as A2; label A3 = policy v3 (fingerprint records the hashes)
    st, model, effort = run.settings_for(cfgs, c), cfgs["defaults"]["model"], cfgs["defaults"]["effort"]
    fx = os.path.join(B, "fixtures", "impl-bugfix")
    meta = json.load(open(os.path.join(fx, "meta.json")))
    prompt = open(os.path.join(fx, meta["prompt_file"])).read().strip()
    ts = time.strftime("%Y%m%d-%H%M%S"); raw = os.path.join(B, "results", "raw", "smoke-a3", ts); os.makedirs(raw)
    rth = run.mktemp("rt-bench-home-")
    for f in ("policy.md", "config.json"):
        if os.path.exists(os.path.join(run.aar_home(), f)):
            shutil.copy(os.path.join(run.aar_home(), f), rth)
    env = {**os.environ, "AAR_HOME": rth}; env.pop("AAR_OFF", None)
    root = run.mktemp(ri.PREFIX); repo = ri.prepare(fx, root)
    rec = {"label": "A3", "fixture": "impl-bugfix", "fingerprint": run.fingerprint("A3", c, model, effort, st, None, True, run.claude_version())}
    sid = sess = None; projs = []
    try:
        t0 = time.time()
        rc, so, err = run.run_child(ri.build_cmd(prompt, model, effort, st, P1_CAP), repo, env, 1500)
        open(os.path.join(raw, "p1.stream.jsonl"), "w").write(so or "")
        ev = run.parse_events(so); sid = ri.sid_of(ev)
        f1, _, _ = run.fields(ev, model)
        sess, projs = ri.find_session(sid, repo)
        sdir = os.path.join(rth, "state", sid)
        rec["p1"] = {"exit": rc, "err": err, "wall_s": round(time.time() - t0, 1), "cost": f1["total_cost_usd"],
                     "telemetry_valid": f1["telemetry_valid"],
                     "metrics": impl_metrics.analyze(ev, impl_metrics.load_subagents(os.path.join(sess, "subagents")) if sess else [], impl_metrics.load_state(sdir)),
                     "eval": eval_impl.evaluate(fx, repo, root), "agent_lines": agent_files(sess)}
        print("p1 cost=%s success=%s" % (rec["p1"]["cost"], rec["p1"]["eval"]["success"]))
        c1 = rec["p1"]["cost"]
        impl = [a for a in rec["p1"]["metrics"]["agents"] if a["agent_type"] == "aar:implementer"]
        if not isinstance(c1, (int, float)) or c1 > P1_CAP or not impl or err or rc:
            rec["p2"] = {"skipped": "cost unknown/over cap, no implementer, or phase-1 error"}
        else:
            left = round(MAX_USD - c1, 4)
            t0 = time.time()
            cmd = ri.build_cmd(FIX, model, effort, st, left) + ["--resume", sid]
            rc2, so2, err2 = run.run_child(cmd, repo, env, 900)
            open(os.path.join(raw, "p2.stream.jsonl"), "w").write(so2 or "")
            ev2 = run.parse_events(so2)
            f2, _, _ = run.fields(ev2, model)
            sess = sess or ri.find_session(sid, repo)[0]
            after = agent_files(sess)
            main_tools = [(b.get("name"), (b.get("input") or {}).get("to")) for e in ev2 if e.get("type") == "assistant" and not e.get("parent_tool_use_id")
                          for b in e["message"].get("content", []) if isinstance(b, dict) and b.get("type") == "tool_use"]
            tr = [str(b.get("content"))[:160] for e in ev2 if e.get("type") == "user" for b in (e.get("message") or {}).get("content", [])
                  if isinstance(b, dict) and b.get("type") == "tool_result"]
            notes = [{"tool_use_id": e.get("tool_use_id"), "status": e.get("status"), "report_chars": len(((e.get("handback_report") or {}).get("text")) or "")}
                     for e in ev2 if e.get("subtype") == "task_notification"]
            rec["p2"] = {"exit": rc2, "err": err2, "wall_s": round(time.time() - t0, 1), "cumulative_cost": f2["total_cost_usd"],
                         "cost": (f2["total_cost_usd"] - c1) if isinstance(f2["total_cost_usd"], (int, float)) else None,
                         "implementer_id": impl[0]["agent_id"], "main_tools": main_tools, "tool_results_head": tr, "notifications": notes,
                         "agent_lines_before": rec["p1"]["agent_lines"], "agent_lines_after": after,
                         "eval_after": eval_impl.evaluate(fx, repo, root),
                         "state_agents": open(os.path.join(sdir, "agents.jsonl")).read() if os.path.exists(os.path.join(sdir, "agents.jsonl")) else None,
                         "canary": json.load(open(os.path.join(sdir, "canary.json"))) if os.path.exists(os.path.join(sdir, "canary.json")) else None}
            print("p2 cost=%s" % rec["p2"]["cost"])
        if sess:
            shutil.copytree(os.path.join(sess, "subagents"), os.path.join(raw, "subagents"), dirs_exist_ok=True)
        if os.path.isdir(os.path.join(rth, "state", sid or "-")):
            shutil.copytree(os.path.join(rth, "state", sid), os.path.join(raw, "state"), dirs_exist_ok=True, ignore=shutil.ignore_patterns(".lock"))
    finally:
        rec["cleanup"] = ri.cleanup(root, repo, projs or ri.find_session(sid, repo)[1])
        json.dump(rec, open(os.path.join(raw, "smoke.json"), "w"), indent=1, default=str)
        print(os.path.join(raw, "smoke.json"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
