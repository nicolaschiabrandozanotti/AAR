#!/usr/bin/env python3
"""Benchmark multi-turno MA (MD-direct) vs MB (MD-delegate) sobre fixtures mt-{s,m,l}. Ver README.md (seccion multi-turno).
Uso: run_mt.py [--sizes s,m,l] [--arms MD-direct,MD-delegate] [--reps N] [--dry-run] [--max-usd M --max-runs N --max-minutes M --timeout S --seed K]
Una "corrida" = 4 turnos (T0 + 3 `--resume`) en un dir temporal con git init. SIN --no-session-persistence (hace falta para reanudar)."""
import argparse, glob, hashlib, json, os, random, re, shutil, signal, subprocess, sys, time

B = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [B, os.path.join(B, "fixtures")]
import gen_mt, run  # noqa: E402

DISCOVERY_TOOLS = ("Agent", "Task", "Read", "Grep", "Bash", "Glob")


def projects_dir():
    return os.environ.get("RT_MT_PROJECTS") or os.path.expanduser("~/.claude/projects")


def tasks_root():
    return os.environ.get("RT_MT_TASKS_ROOT") or "/tmp"


def repo_sha(fx):
    base, rows = os.path.join(fx, "repo"), []
    for p in sorted(glob.glob(os.path.join(base, "**", "*"), recursive=True)):
        if os.path.isfile(p) and "__pycache__" not in p:
            rows.append(os.path.relpath(p, base) + open(p).read())
    return hashlib.sha256("".join(rows).encode()).hexdigest()


def load_fixture(size):
    fx = os.path.join(B, "fixtures", "mt-" + size)
    if not os.path.isdir(os.path.join(fx, "repo")):
        sys.exit("fixture desconocido o sin generar (fixtures/gen_mt.py gen): mt-" + size)
    meta, turns = json.load(open(os.path.join(fx, "meta.json"))), json.load(open(os.path.join(fx, "turns.json")))["turns"]
    if repo_sha(fx) != meta["repo_sha256"]:
        sys.exit("abort: repo de mt-%s no coincide con meta.json (regenerar con gen_mt.py gen)" % size)
    return {"dir": fx, "meta": meta, "turns": turns}


def build_cmd(prompt, model, effort, settings, budget, resume=None):
    c = ["claude", "-p", prompt, "--output-format", "stream-json", "--verbose", "--model", model, "--effort", effort, "--settings", settings]
    if resume:
        c += ["--resume", resume]
    return c + ["--max-budget-usd", "%.4f" % budget]


def turn_prompt(turn, cfg, tid):
    return turn["prompt"] + (" " + cfg["suffix"] if tid == 0 and cfg.get("suffix") else "")  # sufijo solo en T0


def make_plan(sizes, arms, reps, seed):
    """size en orden s,m,l; dentro de cada (size, rep) los brazos se intercalan con un orden fijado por seed."""
    out = []
    for size in sizes:
        for rep in range(1, reps + 1):
            a = list(arms)
            random.Random("%s:%s:%s" % (seed, size, rep)).shuffle(a)
            out += [(size, arm, rep) for arm in a]
    return out


def init_info(ev):
    i = next((e for e in ev if e.get("type") == "system" and e.get("subtype") == "init"), {})
    ls = lambda x: x if isinstance(x, list) else json.loads(x) if isinstance(x, str) and x[:1] == "[" else []
    plugins, mcp = ls(i.get("plugins")), ls(i.get("mcp_servers"))
    nm = lambda x: x.get("name", "") if isinstance(x, dict) else str(x)
    easel = [{"name": nm(x), "status": x.get("status") if isinstance(x, dict) else None} for x in plugins + mcp if "easel" in nm(x).lower()]
    ag = [a if isinstance(a, str) else nm(a) for a in ls(i.get("agents"))]
    return {"easel": easel or None, "easel_loaded": bool(easel), "agents_visible": ag, "n_agents_visible": len(ag), "rt_agents_visible": [a for a in ag if a.startswith("aar:")]}


def main_tool_bytes(ev):
    """Bytes (utf-8) de los tool_result que recibe el orquestador (parent_tool_use_id vacio), total y por herramienta."""
    names, by = {}, {}
    for e in ev:
        m = e.get("message") if isinstance(e.get("message"), dict) else {}
        if e.get("parent_tool_use_id") or not isinstance(m.get("content"), list):
            continue
        for b in m["content"]:
            if e.get("type") == "assistant" and isinstance(b, dict) and b.get("type") == "tool_use":
                names[b.get("id")] = b.get("name")
            elif e.get("type") == "user" and isinstance(b, dict) and b.get("type") == "tool_result":
                n = names.get(b.get("tool_use_id"), "?")
                by[n] = by.get(n, 0) + len(str(run._text(b.get("content"))).encode())
    return sum(by.values()), by


STATIC_MU = ("contextWindow", "maxOutputTokens")  # constantes del modelo, no se acumulan


def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def cum_usage(j):
    """Acumulado de SESION que reporta el result de un `--resume`: {cost, mu:{modelo:{campo:num}}}."""
    mu = j.get("modelUsage") if isinstance(j.get("modelUsage"), dict) else {}
    return {"cost": j.get("total_cost_usd") if _num(j.get("total_cost_usd")) else None,
            "mu": {m: {k: v for k, v in d.items() if _num(v) and k not in STATIC_MU} for m, d in mu.items() if isinstance(d, dict)}}


def delta_usage(cur, prev):
    """acumulado(Tk) - acumulado(Tk-1) por modelo y campo (prev None = T0, su propio valor). -> (delta, errores); decrece algo = no monotono."""
    if prev is None:
        return cur, []
    bad = [m for m in prev["mu"] if m not in cur["mu"]]
    mu = {m: {k: d.get(k, 0) - prev["mu"].get(m, {}).get(k, 0) for k in set(d) | set(prev["mu"].get(m, {}))} for m, d in cur["mu"].items()}
    bad += [m for m, d in mu.items() if any(v < -1e-9 for v in d.values())]
    cost = None if cur["cost"] is None or prev["cost"] is None else cur["cost"] - prev["cost"]
    if cost is not None and cost < -1e-9:
        bad.append("total_cost_usd")
    return {"cost": cost, "mu": mu}, (["cumulative_not_monotonic"] if bad else [])


def turn_metrics(ev, model, turn, tid, arm_suffix, prev_ctx, prev_cum=None):
    """Eventos de UNA invocacion -> registro de turno. Con `--resume` el result trae costo y modelUsage ACUMULADOS de la sesion:
    costo/tokens del turno = acumulado(Tk) - prev_cum (rec['cum_usage'] del turno anterior; T0 = su propio valor)."""
    li = next(i for i in range(len(ev) - 1, -1, -1) if ev[i].get("type") == "result" or "total_cost_usd" in ev[i])
    cum = cum_usage(ev[li])
    dlt, derr = delta_usage(cum, prev_cum)
    if tid > 0 and prev_cum is None:
        derr = ["missing_prev_cumulative"]
    ev = ev[:li] + [{**ev[li], "total_cost_usd": dlt["cost"], "modelUsage": {m: {**ev[li]["modelUsage"][m], **d} for m, d in dlt["mu"].items()}}] + ev[li + 1:]
    r, j, o = run.fields(ev, model)
    if derr:
        r["telemetry_valid"], r["telemetry_errors"] = False, r["telemetry_errors"] + derr
    answer = str(j.get("result", ""))
    chk = gen_mt.check(turn, answer)
    ctx = o["final_context_tokens"]
    tb, by = main_tool_bytes(ev)
    tc = r["tool_calls"]
    mu = j.get("modelUsage") if isinstance(j.get("modelUsage"), dict) else {}
    cost_mu = sum(d.get("costUSD") or 0 for d in mu.values() if isinstance(d, dict)) if mu else None
    rec = {k: r[k] for k in ("total_cost_usd", "duration_ms", "num_turns", "is_error", "tokens_by_model", "total_processed", "orchestrator_tokens", "worker_tokens", "worker_tokens_src",
                             "startup_tokens", "peak_context_tokens", "cache_first", "handoff_mode", "handoff_chars", "handoff_tokens_est", "ack_chars", "tool_calls", "tool_errors",
                             "subagents", "telemetry_valid", "telemetry_errors")}
    rec.update({"semantic": chk["semantic"], "strict": chk["strict"], "check_detail": chk["detail"], "answer_chars": len(answer),
                "orchestrator_context": ctx, "context_growth": None if ctx is None or prev_ctx is None else ctx - prev_ctx,
                "tool_result_bytes": tb, "tool_result_bytes_by_tool": by, "agent_calls": tc.get("Agent", 0) + tc.get("Task", 0),
                "additional_discovery": {t: tc.get(t, 0) for t in DISCOVERY_TOOLS if tc.get(t)}, "cost_from_modelUsage": cost_mu, "cum_usage": cum, "checker": gen_mt.CHECKER,
                "session_id": next((e["session_id"] for e in reversed(ev) if e.get("session_id")), None)})
    if tid == 0:  # el tratamiento solo se aplica en T0: MB debe haber lanzado aar:scout, MA ningun Agent
        used = o["agent_types_used"]
        rec["treatment_ok"] = ("aar:scout" in used) if "scout" in arm_suffix else not used
    rec.update(init_info(ev))
    return rec, answer, ctx


def cleanup(d, sid):
    """Borra el tmp sintetico, su ~/.claude/projects/<dir> y el dir de tareas /tmp/claude-*/<dir>. Solo nombres con prefijo -tmp-rt-bench-mt-."""
    enc = re.sub(r"[^A-Za-z0-9]", "-", d)
    out = {"tmp": d, "tmp_deleted": False, "project_dirs_deleted": [], "task_dirs_deleted": []}
    cands = set(glob.glob(os.path.join(projects_dir(), enc)))
    if sid:
        cands |= {os.path.dirname(p) for p in glob.glob(os.path.join(projects_dir(), "-tmp-rt-bench-mt-*", sid + "*"))}
    for p in sorted(cands):
        if os.path.basename(p).startswith("-tmp-rt-bench-mt-"):
            shutil.rmtree(p, ignore_errors=True)
            out["project_dirs_deleted"].append(p)
    for p in sorted(glob.glob(os.path.join(tasks_root(), "claude-*", enc))):
        if os.path.basename(p).startswith("-tmp-rt-bench-mt-"):
            shutil.rmtree(p, ignore_errors=True)
            out["task_dirs_deleted"].append(p)
    shutil.rmtree(d, ignore_errors=True)
    out["tmp_deleted"] = not os.path.exists(d)
    return out


def prepare(fx, d):
    shutil.copytree(os.path.join(fx["dir"], "repo"), d, dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__"))
    subprocess.run(["git", "init", "-q"], cwd=d, check=True)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--sizes", default="s,m,l")
    ap.add_argument("--arms", default="MD-direct,MD-delegate", help="MA,MB (nombres de configs.json)")
    ap.add_argument("--reps", type=int, default=1)
    ap.add_argument("--model")
    ap.add_argument("--effort")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--max-usd", type=float, default=12.0, help="acumulado entre TODOS los turnos de todas las corridas")
    ap.add_argument("--max-runs", type=int, default=6, help="corridas de 4 turnos")
    ap.add_argument("--max-minutes", type=float, default=90)
    ap.add_argument("--timeout", type=int, default=600, help="por turno")
    ap.add_argument("--floor-usd", type=float, default=0.80, help="cota inferior por corrida de 4 turnos; 0 desactiva")
    ap.add_argument("--seed", type=int)
    ap.add_argument("--out-dir", default=os.path.join(B, "results"))
    a = ap.parse_args(argv)
    cfgs = json.load(open(os.path.join(B, "configs.json")))
    arms, sizes = a.arms.split(","), a.sizes.split(",")
    for n in arms:
        if n not in cfgs["configs"]:
            sys.exit("config desconocida: " + n)
    fxs = {s: load_fixture(s) for s in sizes}
    seed = a.seed if a.seed is not None else random.randrange(1 << 30)
    plan = make_plan(sizes, arms, a.reps, seed)
    for bad, msg in ((a.max_usd <= 0, "--max-usd debe ser > 0"), (a.max_runs < 1 or a.max_minutes <= 0 or a.timeout < 1 or a.reps < 1, "limites invalidos"),
                     (len(plan) > a.max_runs, "plan de %d corridas > --max-runs %d" % (len(plan), a.max_runs)),
                     (len(plan) * a.floor_usd > a.max_usd, "cota inferior %d x %.2f > --max-usd %.2f (usar --floor-usd 0 para saltear)" % (len(plan), a.floor_usd, a.max_usd))):
        if bad:
            print("rechazado: " + msg, file=sys.stderr)
            return 2
    model, effort = a.model or cfgs["defaults"]["model"], a.effort or cfgs["defaults"]["effort"]
    nt = len(next(iter(fxs.values()))["turns"])
    print("plan: %d corridas x %d turnos, max-usd %.2f (acumulado), max-minutes %g, timeout %ds/turno, seed %d, model %s effort %s" % (len(plan), nt, a.max_usd, a.max_minutes, a.timeout, seed, model, effort))
    print("orden (seed %d): %s" % (seed, " | ".join("%s r%d: %s" % (s, r, ">".join(x[1] for x in plan if x[0] == s and x[2] == r)) for s in sizes for r in range(1, a.reps + 1))))
    for s in sizes:
        m = fxs[s]["meta"]
        print("fixture mt-%s: %s" % (s, json.dumps({k: m[k] for k in ("total_bytes", "relevant_bytes", "min_read_bytes", "n_files", "n_true_entrypoints", "max_hops", "n_decoys", "effective_cap_pct", "t2_flag", "t3_entrypoint")})))
    version = run.claude_version()
    seen, items = set(), []
    for size, arm, rep in plan:
        c = cfgs["configs"][arm]
        st = run.settings_for(cfgs, c)
        items.append((size, arm, rep, c, st, run.fingerprint(arm, c, model, effort, st, None, arm not in seen, version)))
        seen.add(arm)
    if a.dry_run:
        for i, (size, arm, rep, c, st, fp) in enumerate(items, 1):
            print("[run %d/%d %s %s rep%d]" % (i, len(plan), size, arm, rep))
            for t, turn in enumerate(fxs[size]["turns"]):
                print("  %s %s" % (turn["id"], json.dumps(build_cmd(turn_prompt(turn, c, t), model, effort, st, a.max_usd, None if t == 0 else "<SESSION_ID_T0>"), ensure_ascii=False)))
            print("  fingerprint: " + json.dumps(fp))
        return 0
    os.makedirs(os.path.join(a.out_dir, "raw"), exist_ok=True)
    ts = time.strftime("%Y%m%d-%H%M%S")
    out = open(os.path.join(a.out_dir, "mt-%s.jsonl" % ts), "a", buffering=1)
    emit = lambda r: (out.write(json.dumps(r) + "\n"), out.flush())
    emit({"type": "plan", "seed": seed, "order": [[s, ar, r] for s, ar, r, *_ in items], "max_usd": a.max_usd, "model": model, "effort": effort, "version": version,
          "fixtures": {s: fxs[s]["meta"] for s in sizes}})
    run.state["interrupted"] = False
    old = signal.signal(signal.SIGINT, run.on_sigint), signal.signal(signal.SIGTERM, run.on_sigint)
    rth = run.mktemp("rt-bench-home-")
    for f in ("policy.md", "config.json"):
        if os.path.exists(os.path.join(run.aar_home(), f)):
            shutil.copy(os.path.join(run.aar_home(), f), rth)
    spent, stop, deadline = 0.0, None, time.time() + a.max_minutes * 60
    for idx, (size, arm, rep, c, st, fp) in enumerate(items):
        if stop:
            break
        fx, run_id = fxs[size], "mt-%s-%s-%s-r%d" % (ts, size, arm, rep)
        d = run.mktemp("rt-bench-mt-")
        sid, prev_ctx, prev_cum, cum_cost, cum_tok, done, err = None, None, None, 0.0, 0, 0, None
        emit({"type": "run_start", "run_id": run_id, "size": size, "arm": arm, "rep": rep, "run_index": idx, "fingerprint": fp, "tmp": d})
        try:
            prepare(fx, d)
            env = {**os.environ, "AAR_HOME": rth}
            env.pop("AAR_OFF", None)
            for t, turn in enumerate(fx["turns"]):
                left_usd, left_s = a.max_usd - spent, deadline - time.time()
                stop = "interrupted" if run.state["interrupted"] else "budget_exhausted" if left_usd <= 0 else "time_exhausted" if left_s <= 0 else None
                if stop:
                    break
                prompt = turn_prompt(turn, c, t)
                rec = {"type": "turn", "run_id": run_id, "size": size, "arm": arm, "rep": rep, "run_index": idx, "turn": t, "turn_id": turn["id"], "fingerprint": fp, "resumed_from": sid}
                t0 = time.time()
                rc, so, err = run.run_child(build_cmd(prompt, model, effort, st, left_usd, sid), d, env, min(a.timeout, left_s))
                rec.update({"exit_code": rc, "wall_s": round(time.time() - t0, 2)})
                ev = None
                if so:  # stream crudo (solo fixtures sinteticos): permite recomputar
                    rec["raw"] = "raw/%s-T%d.jsonl" % (run_id, t)
                    open(os.path.join(a.out_dir, rec["raw"]), "w").write(so)
                if not err:
                    try:
                        ev = run.parse_events(so)
                    except ValueError as e:
                        err = "invalid_json: %s" % e
                if ev is not None:
                    try:
                        m, answer, ctx = turn_metrics(ev, model, turn, t, c.get("suffix") or "", prev_ctx, prev_cum)
                        rec.update(m)
                        open(os.path.join(a.out_dir, "raw", "%s-T%d.answer.txt" % (run_id, t)), "w").write(answer)
                        prev_ctx = ctx if ctx is not None else prev_ctx
                        prev_cum = rec["cum_usage"]
                    except Exception as e:  # error del collector: se registra y se detiene
                        err = "collector_error: %s: %s" % (type(e).__name__, e)
                cost = rec.get("total_cost_usd")
                cost = cost if isinstance(cost, (int, float)) and not isinstance(cost, bool) else None
                rec["total_cost_usd"] = cost  # costo DEL TURNO (delta del acumulado de sesion); None = UNKNOWN, nunca 0
                spent += cost or 0
                cum_cost += cost or 0
                cum_tok += rec.get("total_processed") or 0
                rec.update({"cost_turn": cost, "cost_cum": None if cost is None else round(cum_cost, 6), "tokens_cum": cum_tok, "spent_batch_usd": round(spent, 6)})
                if not err and cost is None:
                    err = "cost_unknown"
                if not err and rec.get("telemetry_valid") is False:
                    err = "telemetry_invalid: " + ",".join(rec.get("telemetry_errors") or [])
                if not err and rec.get("is_error"):
                    err = "result_is_error"
                if not err and rc != 0:
                    err = "exit_code_%s" % rc
                if not err and not rec.get("session_id"):
                    err = "session_missing"
                if err:
                    rec["error"] = err
                emit(rec)
                print("%s %s r%d %s sem=%s strict=%s cost=%s cum=%s%s" % (size, arm, rep, turn["id"], rec.get("semantic"), rec.get("strict"), cost, round(spent, 4), " ERROR " + err if err else ""))
                if err:
                    break
                done += 1
                sid = rec["session_id"]
        except Exception as e:  # fallo del propio harness (git, fixture)
            err = "harness_error: %s: %s" % (type(e).__name__, e)
        finally:
            emit({"type": "run_end", "run_id": run_id, "turns_done": done, "error": err, "stop": stop, "cleanup": cleanup(d, sid)})
        if err:
            stop = "interrupted" if err == "interrupted" else err.split(":")[0]
    if stop:
        emit({"type": "stop", "reason": stop, "spent_usd_known": round(spent, 6)})
        print("detenido: %s (gasto medido %.4f USD)" % (stop, spent))
    shutil.rmtree(rth, ignore_errors=True)
    out.close()
    signal.signal(signal.SIGINT, old[0]); signal.signal(signal.SIGTERM, old[1])
    return run.STOP.get(stop, 1 if stop else 0)


if __name__ == "__main__":
    sys.exit(main())
