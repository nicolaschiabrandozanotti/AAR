#!/usr/bin/env python3
"""P03: A0 (runtime off) vs A2 (runtime on) on complete implementation tasks (impl-bugfix, impl-sdd). Single turn, identical prompt.

python3 run_impl.py --dry-run                      # plan + cost estimate, launches nothing
python3 run_impl.py [--max-usd 12.5 --max-runs 4 --seed K]
Order: pairs (bugfix A0/A2, then sdd A0/A2), order inside a pair by seed. Before each pair the remaining budget must be >= the pair estimate.
Guard: UNKNOWN cost / invalid telemetry / exit != 0 / timeout / evaluator error -> stop, nothing is relaunched.
"""
import argparse, glob, json, os, random, re, shutil, signal, subprocess, sys, time

B = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, B)
import eval_impl, freeze_p03, impl_metrics, run

PREFIX = "rt-bench-impl-"
PROJ_PREFIX = "-tmp-rt-bench-impl-"
# ESTIMATE (USD per run: lo, mid, hi), NOT measured. Anchors: real routing minimal task ~0.42; multi-turn discovery 0.6-1.0 per run.
# These tasks read ~15-25 files, edit, and iterate on tests (25-45 tool calls, Opus medium); A2 adds subagent startups.
EST = {("bugfix", "A0"): (0.9, 1.4, 2.2), ("bugfix", "A2"): (1.1, 1.8, 3.0),
       ("sdd", "A0"): (1.2, 1.9, 3.0), ("sdd", "A2"): (1.4, 2.4, 4.0)}
ALLOWED = ",".join("Bash(%s:*)" % c for c in ("python3", "python", "git status", "git diff", "git log", "git show", "ls", "cat", "grep", "find",
                                              "head", "tail", "wc", "diff", "sed", "mkdir", "pwd"))


def projects_dir():
    return os.environ.get("RT_IMPL_PROJECTS") or os.path.expanduser("~/.claude/projects")


def tasks_root():
    return os.environ.get("RT_IMPL_TASKS_ROOT") or "/tmp"


def pair_est(fx, arms, k=2):
    return sum(EST[(fx, a)][k] for a in arms)


def build_cmd(prompt, model, effort, settings, budget):
    return ["claude", "-p", prompt, "--model", model, "--effort", effort, "--output-format", "stream-json", "--verbose",
            "--settings", settings, "--max-budget-usd", "%.4f" % budget]


def make_plan(fixtures, arms, seed):
    plan = []
    for fx in fixtures:
        a = list(arms)
        random.Random("%s:%s" % (seed, fx)).shuffle(a)
        plan += [(fx, x) for x in a]
    return plan


def enc(path):
    return re.sub(r"[^A-Za-z0-9]", "-", path)


def prepare(fx_dir, root):
    repo = os.path.join(root, "repo")
    shutil.copytree(os.path.join(fx_dir, "repo"), repo, ignore=shutil.ignore_patterns("__pycache__"))
    g = lambda *a: subprocess.run(["git", "-c", "user.name=bench", "-c", "user.email=bench@localhost", *a], cwd=repo, check=True, capture_output=True)
    g("init", "-q"); g("add", "-A"); g("commit", "-qm", "initial")
    return repo


def find_session(sid, repo):
    """-> (session dir with subagents/, project dirs matching this run) under ~/.claude/projects, only bench-impl prefixes."""
    cands = {p for p in glob.glob(os.path.join(projects_dir(), PROJ_PREFIX + "*"))
             if os.path.basename(p) == enc(repo) or (sid and os.path.exists(os.path.join(p, sid)))
             or (sid and os.path.exists(os.path.join(p, sid + ".jsonl")))}
    sess = next((os.path.join(p, sid) for p in sorted(cands) if sid and os.path.isdir(os.path.join(p, sid))), None)
    return sess, sorted(cands)


def cleanup(root, repo, projs):
    out = {"tmp": root, "project_dirs_deleted": [], "task_dirs_deleted": []}
    for p in projs:
        if os.path.basename(p).startswith(PROJ_PREFIX):
            shutil.rmtree(p, ignore_errors=True)
            out["project_dirs_deleted"].append(p)
    for p in glob.glob(os.path.join(tasks_root(), "claude-*", enc(repo))):
        if os.path.basename(p).startswith(PROJ_PREFIX):
            shutil.rmtree(p, ignore_errors=True)
            out["task_dirs_deleted"].append(p)
    shutil.rmtree(root, ignore_errors=True)
    out["tmp_deleted"] = not os.path.exists(root)
    return out


def sid_of(ev):
    return next((e.get("session_id") for e in ev if e.get("type") == "system" and e.get("subtype") == "init" and e.get("session_id")),
                next((e.get("session_id") for e in reversed(ev) if e.get("session_id")), None))


def run_one(a, fx, arm, cfgs, fx_dir, meta, prompt, left_usd, left_s, rth, ts, idx, cold, version):
    c = cfgs["configs"][arm]
    settings = run.settings_for(cfgs, c)
    model, effort = cfgs["defaults"]["model"], cfgs["defaults"]["effort"]
    run_id = "%s-%s-%s" % (ts, fx, arm)
    rec = {"type": "run", "run_id": run_id, "fixture": fx, "arm": arm, "run_index": idx}
    root = run.mktemp(PREFIX)
    repo = os.path.join(root, "repo")
    projs, sid = [], None
    raw = os.path.join(a.out_dir, "raw", "p03", run_id)
    try:
        repo = prepare(fx_dir, root)
        env = {**os.environ, "AAR_HOME": rth}
        env.pop("AAR_OFF", None)
        fp = run.fingerprint(arm, c, model, effort, settings, None, cold, version)
        rec["fingerprint"] = fp
        t0 = time.time()
        rc, so, err = run.run_child(build_cmd(prompt, model, effort, settings, left_usd), repo, env, min(a.timeout, left_s))
        rec.update({"exit_code": rc, "wall_s": round(time.time() - t0, 1)})
        os.makedirs(raw, exist_ok=True)
        if so:
            open(os.path.join(raw, "stream.jsonl"), "w").write(so)
        ev = None
        if not err:
            try:
                ev = run.parse_events(so)
            except ValueError as e:
                err = "invalid_json: %s" % e
        if ev is not None:
            try:
                sid = sid_of(ev)
                fields, j, o = run.fields(ev, model)
                sess, projs = find_session(sid, repo)
                subs = impl_metrics.load_subagents(os.path.join(sess, "subagents")) if sess else []
                sdirs = [os.path.join(rth, "state", sid or "-"), os.path.expanduser("~/.claude/runtime/state/%s" % sid)]
                sdir = next((d for d in sdirs if os.path.isdir(d)), None)
                state = impl_metrics.load_state(sdir)
                rec["metrics"] = impl_metrics.analyze(ev, subs, state)
                rec["telemetry_valid"], rec["telemetry_errors"] = fields["telemetry_valid"], fields["telemetry_errors"]
                rec["total_cost_usd"] = fields["total_cost_usd"]
                rec["session_id"], rec["subagent_transcripts"] = sid, len(subs)
                rec["state_dir_found"] = bool(sdir)
                for s in subs:  # copy transcripts + meta, then the project dir is deleted
                    sd = os.path.join(raw, "subagents")
                    os.makedirs(sd, exist_ok=True)
                    for f in glob.glob(os.path.join(sess, "subagents", "agent-%s*" % s["agent_id"])):
                        shutil.copy(f, sd)
                if sdir:
                    shutil.copytree(sdir, os.path.join(raw, "state"), dirs_exist_ok=True, ignore=shutil.ignore_patterns(".lock"))
                reasons = []
                if arm == "A0":  # A0 must not have runtime state nor aar:* agents
                    reasons = (["runtime state present"] if state.get("present") else []) + \
                              ["observed %s" % x for x in (o["agents_available"] or []) + o["agent_types_used"] if str(x).startswith("aar:")]
                rec["contam_reasons"], rec["contaminated"] = reasons, bool(reasons)
            except Exception as e:
                err = "collector_error: %s: %s" % (type(e).__name__, e)
        cost = rec.get("total_cost_usd")
        cost = cost if isinstance(cost, (int, float)) and not isinstance(cost, bool) else None
        rec["total_cost_usd"] = cost  # None = UNKNOWN, never 0
        if not err and cost is None:
            err = "cost_unknown"
        if not err and rec.get("telemetry_valid") is False:
            err = "telemetry_invalid: " + ",".join(rec.get("telemetry_errors") or [])
        if not err and rc != 0:
            err = "exit_code_%s" % rc
        if ev is not None:  # evaluate the result even when the run failed later; evaluator errors stop the batch
            try:
                rec["eval"] = eval_impl.evaluate(fx_dir, repo, root)
                os.makedirs(raw, exist_ok=True)
                json.dump(rec["eval"], open(os.path.join(raw, "eval.json"), "w"), indent=1, sort_keys=True)
                open(os.path.join(raw, "result.patch"), "w").write(
                    subprocess.run(["git", "diff", "HEAD"], cwd=repo, capture_output=True, text=True).stdout +
                    "".join("\n# untracked: %s\n" % f for f in subprocess.run(["git", "ls-files", "-o", "--exclude-standard"], cwd=repo, capture_output=True, text=True).stdout.split()))
            except Exception as e:
                err = err or "eval_error: %s: %s" % (type(e).__name__, e)
        if err:
            rec["error"] = err
    except Exception as e:
        err = rec["error"] = "harness_error: %s: %s" % (type(e).__name__, e)
    finally:
        rec["raw"] = os.path.relpath(raw, a.out_dir) if os.path.isdir(raw) else None
        rec["cleanup"] = cleanup(root, repo, projs or find_session(sid, repo)[1])
    return rec


def estimate_lines(plan, arms_budget=None):
    rows = ["estimate (USD, ESTIMATE not measured; lo/mid/hi per run):"]
    for fx, arm in plan:
        rows.append("  %-7s %-3s %.2f / %.2f / %.2f" % ((fx, arm) + EST[(fx, arm)]))
    fxs = list(dict.fromkeys(f for f, _ in plan))
    for f in fxs:
        arms = [x for g, x in plan if g == f]
        rows.append("  pair %-7s lo %.2f  mid %.2f  hi %.2f" % (f, pair_est(f, arms, 0), pair_est(f, arms, 1), pair_est(f, arms, 2)))
    tot = [sum(EST[p][k] for p in plan) for k in range(3)]
    rows.append("  total   lo %.2f  mid %.2f  hi %.2f" % tuple(tot))
    return rows, tot


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--fixtures", default="bugfix,sdd")
    ap.add_argument("--arms", default="A0,A2")
    ap.add_argument("--seed", type=int)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--max-usd", type=float, default=12.5)
    ap.add_argument("--max-runs", type=int, default=4)
    ap.add_argument("--pair-estimate-usd", type=float, default=None,
                    help="override del estimado del par (p.ej. derivado de costos medidos); queda registrado en el plan")
    ap.add_argument("--max-minutes", type=float, default=90)
    ap.add_argument("--timeout", type=int, default=1200, help="per run, seconds")
    ap.add_argument("--out-dir", default=os.path.join(B, "results"))
    a = ap.parse_args(argv)
    bad = freeze_p03.verify(B)
    if bad:
        print("abort: P03 frozen files do not match P03_FROZEN.json:\n  " + "\n  ".join(bad), file=sys.stderr)
        return 3
    cfgs = json.load(open(os.path.join(B, "configs.json")))
    fixtures, arms = a.fixtures.split(","), a.arms.split(",")
    for x in fixtures:
        if ("%s" % x, arms[0]) not in EST:
            print("unknown fixture: " + x, file=sys.stderr); return 2
    for x in arms:
        if x not in cfgs["configs"] or cfgs["configs"][x]["runtime"] not in ("original", "on"):
            print("arm must be A0 or A2: " + x, file=sys.stderr); return 2
    seed = a.seed if a.seed is not None else random.randrange(1 << 30)
    plan = make_plan(fixtures, arms, seed)
    for badc, msg in ((a.max_usd <= 0, "--max-usd must be > 0"), (a.max_runs < 1 or a.max_minutes <= 0 or a.timeout < 1, "invalid limits"),
                      (len(plan) > a.max_runs, "plan of %d runs > --max-runs %d" % (len(plan), a.max_runs))):
        if badc:
            print("rejected: " + msg, file=sys.stderr); return 2
    version = run.claude_version()
    print("plan: %d runs %s seed %d, max-usd %.2f, max-runs %d, timeout %ds" % (len(plan), plan, seed, a.max_usd, a.max_runs, a.timeout))
    fx_dirs = {f: os.path.join(B, "fixtures", "impl-" + f) for f in fixtures}
    meta = {f: json.load(open(os.path.join(d, "meta.json"))) for f, d in fx_dirs.items()}
    prompts = {f: open(os.path.join(d, meta[f]["prompt_file"])).read().strip() for f, d in fx_dirs.items()}
    lines, tot = estimate_lines(plan)
    if a.dry_run:
        seen = set()
        for fx, arm in plan:
            c = cfgs["configs"][arm]
            st = run.settings_for(cfgs, c)
            print("[%s %s] %s" % (fx, arm, json.dumps(build_cmd(prompts[fx], cfgs["defaults"]["model"], cfgs["defaults"]["effort"], st, a.max_usd), ensure_ascii=False)))
            print("   fingerprint: " + json.dumps(run.fingerprint(arm, c, cfgs["defaults"]["model"], cfgs["defaults"]["effort"], st, None, arm not in seen, version)))
            seen.add(arm)
        print("\n".join(lines))
        left, ok = a.max_usd, True
        for f in fixtures:
            need = pair_est(f, arms, 2)
            if left < need:
                print("  WOULD STOP before pair %s: remaining %.2f < pair hi estimate %.2f" % (f, left, need)); ok = False
                break
            left -= pair_est(f, arms, 1)  # expected spend for the projection
        print("  budget check (hi estimate must fit the remaining budget before each pair): %s" % ("OK" if ok else "INSUFFICIENT"))
        return 0
    os.makedirs(a.out_dir, exist_ok=True)
    ts = time.strftime("%Y%m%d-%H%M%S")
    out = open(os.path.join(a.out_dir, "impl-%s.jsonl" % ts), "a", buffering=1)

    def emit(r):
        out.write(json.dumps(r) + "\n"); out.flush()

    emit({"type": "plan", "seed": seed, "order": plan, "max_usd": a.max_usd, "max_runs": a.max_runs, "version": version,
          "estimate_total": tot, "pair_estimate_override": a.pair_estimate_usd, "frozen": json.load(open(os.path.join(B, "fixtures", "P03_FROZEN.json")))["frozen_at"]})
    run.state["interrupted"] = False
    old = signal.signal(signal.SIGINT, run.on_sigint), signal.signal(signal.SIGTERM, run.on_sigint)
    rth = run.mktemp("rt-bench-home-")
    for f in ("policy.md", "config.json"):
        if os.path.exists(os.path.join(run.aar_home(), f)):
            shutil.copy(os.path.join(run.aar_home(), f), rth)
    spent, stop, seen, idx = 0.0, None, set(), 0
    deadline = time.time() + a.max_minutes * 60
    last_pair = None
    pe = (lambda fx: a.pair_estimate_usd) if a.pair_estimate_usd is not None else (lambda fx: pair_est(fx, [x for g, x in plan if g == fx], 2))
    for fx, arm in plan:
        left_usd, left_s = a.max_usd - spent, deadline - time.time()
        if run.state["interrupted"]:
            stop = "interrupted"
        elif left_usd <= 0:
            stop = "budget_exhausted"
        elif left_s <= 0:
            stop = "time_exhausted"
        elif fx != last_pair and left_usd < pe(fx):
            stop = "budget_insufficient_for_pair"
            print("detenido: restante %.2f < estimado del par %s %.2f" % (left_usd, fx, pe(fx)))
        if stop:
            break
        last_pair = fx
        idx += 1
        rec = run_one(a, fx, arm, cfgs, fx_dirs[fx], meta[fx], prompts[fx], left_usd, left_s, rth, ts, idx, arm not in seen, version)
        seen.add(arm)
        emit(rec)
        spent += rec.get("total_cost_usd") or 0
        ev_ = rec.get("eval") or {}
        print("%s %s success=%s cost=%s%s" % (fx, arm, ev_.get("success"), rec.get("total_cost_usd"), " ERROR " + rec["error"] if rec.get("error") else ""))
        if rec.get("error"):
            stop = "interrupted" if rec["error"] == "interrupted" else rec["error"].split(":")[0]
            break
    if stop:
        emit({"type": "stop", "reason": stop, "spent_usd_known": round(spent, 6)})
        print("detenido: %s (gasto medido %.4f USD)" % (stop, spent))
    shutil.rmtree(rth, ignore_errors=True)
    out.close()
    signal.signal(signal.SIGINT, old[0]); signal.signal(signal.SIGTERM, old[1])
    return run.STOP.get(stop, 1 if stop else 0)


if __name__ == "__main__":
    sys.exit(main())
