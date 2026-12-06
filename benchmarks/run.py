#!/usr/bin/env python3
"""Harness aislado con budget guard. Ver README.md.
Uso: run.py --config A0,A1|A2|variants|md|cv|all --task T --reps N [--dry-run] [--max-usd M --max-runs N --max-minutes M --timeout S]"""
import argparse, glob, hashlib, json, os, random, shutil, signal, subprocess, sys, tempfile, time

B = os.path.dirname(os.path.abspath(__file__))
SCOUT_DESC = "Discovery barato y read-only (ablation del bench)."
STOP = {"interrupted": 130}  # codigo de salida por razon; el resto de razones = 1
state = {"child": None, "interrupted": False}


def plugin_root():
    return os.environ.get("AAR_PLUGIN_ROOT") or os.path.join(os.path.dirname(B), "plugin")


def aar_home():
    """Dir holding policy.md (+ optional config.json) copied into each run's temp AAR_HOME. Default: <plugin>/runtime."""
    return os.environ.get("AAR_HOME") or os.path.join(plugin_root(), "runtime")


def sha(data):
    return hashlib.sha256(data if isinstance(data, bytes) else data.encode()).hexdigest()


def sha_file(p):
    try:
        return sha(open(p, "rb").read())
    except OSError:
        return None


def jdump(o):
    return json.dumps(o, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def settings_for(cfgs, c):
    return jdump({"enabledPlugins": {cfgs["plugin"]: c["runtime"] != "original"}})


def agents_for(c):
    if not c.get("scout_prompt"):
        return None
    body = "\n".join(open(os.path.join(B, "agents", f)).read() for f in c["scout_prompt"])
    return jdump({"rt-bench-scout": {"description": SCOUT_DESC, "prompt": body, "tools": ["Read", "Grep", "Glob", "Bash"], "model": "haiku"}})


def cmd_for(prompt, model, effort, settings, agents, fmt, budget=None):
    c = ["claude", "-p", prompt, "--model", model, "--effort", effort, "--no-session-persistence", "--settings", settings]
    c += ["--output-format", "stream-json", "--verbose"] if fmt == "stream-json" else ["--output-format", "json"]
    if agents:
        c += ["--agents", agents]
    return c + ["--max-budget-usd", "%.4f" % budget] if budget is not None else c


def claude_version():
    try:
        return subprocess.run(["claude", "--version"], capture_output=True, text=True, timeout=20).stdout.strip() or "UNKNOWN"
    except Exception:
        return "UNKNOWN"


def mktemp(prefix):
    d = tempfile.mkdtemp(prefix=prefix, dir="/tmp")  # explicit: ignore TMPDIR (the session scratch must not be used)
    if d.startswith("/tmp/claude-"):
        shutil.rmtree(d, ignore_errors=True)
        sys.exit("abort: temp dir under /tmp/claude-: " + d)
    return d


def plugin_cache():
    c = os.environ.get("AAR_PLUGIN_CACHE")
    if c:
        return c
    cfg = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude")
    g = sorted(glob.glob(os.path.join(cfg, "plugins", "cache", "aar", "aar", "*/")))
    return g[-1].rstrip("/") if g else plugin_root()  # not installed: fingerprint the source tree


def fingerprint(name, c, model, effort, settings, agents, cold, version):
    R = aar_home()
    root = plugin_root()  # the code tree, not AAR_HOME (tests/bench use a temp one)
    cache, src = plugin_cache(), root
    rels = lambda b: sorted(os.path.relpath(p, b) for p in glob.glob(os.path.join(b, "agents", "*.md")) + glob.glob(os.path.join(b, "hooks", "hooks.json")))
    stale = rels(cache) != rels(src) or any(sha_file(os.path.join(cache, f)) != sha_file(os.path.join(src, f)) for f in rels(src))
    return {"claude_version": version, "config": name, "runtime": c["runtime"], "model": model, "effort": effort,
            "policy_sha256": sha_file(os.path.join(R, "policy.md")),
            "hook_sha256": sha_file(os.path.join(root, "runtime", "aar_hook.py")),
            "plugin_hooks_sha256": sha_file(os.path.join(cache, "hooks", "hooks.json")),
            "plugin_agents_sha256": {os.path.basename(p): sha_file(p) for p in sorted(glob.glob(os.path.join(cache, "agents", "*.md")))},
            "plugin_cache_stale": stale,
            "settings_sha256": sha(settings), "agents_sha256": sha(agents) if agents else None,
            "cache_condition": "cold" if cold else "warm"}


def parse_events(text):
    """stdout -> lista de eventos. Acepta dict unico (--output-format json), lista (json verbose) o JSONL (stream-json)."""
    try:
        j = json.loads(text)
        ev = j if isinstance(j, list) else [j]
    except ValueError:
        ev = []
        for ln in text.splitlines():
            if ln.strip():
                ev.append(json.loads(ln))  # ValueError si hay JSON truncado
    ev = [e for e in ev if isinstance(e, dict)]
    if not any(e.get("type") == "result" or "total_cost_usd" in e for e in ev):
        raise ValueError("sin evento result")
    return ev


def _ctx(u):
    return sum(u.get(k) or 0 for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))


def _text(x):
    return "".join(t.get("text", "") for t in x if isinstance(t, dict)) if isinstance(x, list) else x or ""


def observe(ev):
    """Lo observable en los eventos del orquestador (parent_tool_use_id vacio). [MEASURED] salvo *_est."""
    o = {"agents_available": None, "skills_available": None, "main_model": None, "agent_types_used": [], "subagents": {},
         "tool_calls": {}, "tool_errors": 0, "startup_tokens": None, "peak_context_tokens": None, "final_context_tokens": None,
         "cache_first": None, "ack_chars": 0, "handoff_chars": None, "handoff_tokens_est": None, "handoff_mode": "none"}
    kind, msgs, tools, ack, real, modes = {}, {}, {}, {}, {}, set()
    for e in ev:
        m = e.get("message") if isinstance(e.get("message"), dict) else {}
        main = not e.get("parent_tool_use_id")
        if e.get("type") == "system" and e.get("subtype") == "init" and o["agents_available"] is None:
            o["agents_available"], o["skills_available"], o["main_model"] = e.get("agents"), e.get("skills"), e.get("model")
        elif e.get("type") == "assistant" and main and isinstance(m.get("usage"), dict):
            msgs[m.get("id") or id(e)] = m["usage"]  # un message.id llega en varios eventos (uno por bloque); gana el ultimo usage
            for b in m.get("content") or []:
                if isinstance(b, dict) and b.get("type") == "tool_use":
                    tools[b.get("id")] = b.get("name")
                    if b.get("name") in ("Agent", "Task"):
                        kind[b.get("id")] = (b.get("input") or {}).get("subagent_type") or "general-purpose"
        elif e.get("type") == "user" and main and isinstance(m.get("content"), list):
            for b in m["content"]:
                if isinstance(b, dict) and b.get("type") == "tool_result":
                    o["tool_errors"] += bool(b.get("is_error"))
                    if b.get("tool_use_id") in kind:
                        ack[b["tool_use_id"]] = _text(b.get("content"))
        elif e.get("type") == "system" and e.get("subtype") == "task_notification" and e.get("tool_use_id") in kind:
            t = (e.get("handback_report") or {}).get("text") if isinstance(e.get("handback_report"), dict) else None
            if isinstance(t, str):
                real[e["tool_use_id"]] = len(t)
            u = e.get("usage") or {}
            s = o["subagents"].setdefault(kind[e["tool_use_id"]], {"total_tokens": 0, "tool_uses": 0, "duration_ms": 0})
            for k in s:
                s[k] += u.get(k) or 0
    for n in tools.values():
        o["tool_calls"][n] = o["tool_calls"].get(n, 0) + 1
    o["agent_types_used"] = list(kind.values())
    for i in kind:
        if i in real:  # async: el informe real llega en task_notification, el tool_result es solo el acuse
            modes.add("async"); o["ack_chars"] += len(ack.get(i, ""))
        elif i in ack and not ack[i].startswith("Async agent launched"):  # un acuse async sin task_notification = informe ausente
            modes.add("sync"); real[i] = len(ack[i])
        else:
            modes.add("missing")
    if modes:
        o["handoff_mode"] = "missing" if "missing" in modes else modes.pop() if len(modes) == 1 else "mixed"
        if o["handoff_mode"] != "missing":
            o["handoff_chars"] = sum(real.values())
            o["handoff_tokens_est"] = round(o["handoff_chars"] / 4)  # [ESTIMATE] chars/4
    ctx = [_ctx(u) for u in msgs.values()]
    if ctx:
        o["startup_tokens"], o["peak_context_tokens"], o["final_context_tokens"] = ctx[0], max(ctx), ctx[-1]
        u0 = next(iter(msgs.values()))
        cr, cc = u0.get("cache_read_input_tokens") or 0, u0.get("cache_creation_input_tokens") or 0
        o["cache_first"] = {"cache_read": cr, "cache_creation": cc, "observed": "cold" if cr < 0.5 * ctx[0] else "warm"}
    return o


def model_tokens(mu):
    g = lambda d, k: d.get(k) or 0
    return {m: {"input": g(d, "inputTokens"), "output": g(d, "outputTokens"), "cache_creation": g(d, "cacheCreationInputTokens"),
                "cache_creation_5m": g(d, "cacheCreationEphemeral5mInputTokens"), "cache_creation_1h": g(d, "cacheCreationEphemeral1hInputTokens"),
                "cache_read": g(d, "cacheReadInputTokens"), "thinking": g(d, "thinkingTokens")} for m, d in mu.items() if isinstance(d, dict)}


def processed(t):
    """total_processed = input + output + cache_creation + cache_read (thinking ya va dentro de output; 5m/1h son desglose de cache_creation)."""
    return t["input"] + t["output"] + t["cache_creation"] + t["cache_read"]


def fields(ev, model):
    """Eventos -> telemetria derivada (sin check ni fingerprint). Totales desde modelUsage del ULTIMO result (acumulado de sesion);
    result.usage es solo del ultimo turno y no se usa."""
    j = next(e for e in reversed(ev) if e.get("type") == "result" or "total_cost_usd" in e)
    o = observe(ev)
    mu = j.get("modelUsage") if isinstance(j.get("modelUsage"), dict) else {}
    bm = model_tokens(mu)
    main = o["main_model"] if o["main_model"] in bm else next((m for m in bm if model and model in m), None)
    total = sum(processed(t) for t in bm.values())
    orch = processed(bm[main]) if main else None
    worker = total - orch if main else None
    src = "modelUsage"
    sub = sum(s["total_tokens"] for s in o["subagents"].values())
    if main and worker == 0 and sub:  # orquestador y subagente comparten modelo: modelUsage los mezcla; se separa con el usage del subagente
        worker, orch, src = sub, total - sub, "subagent_usage"
    errs = []
    if not isinstance(j.get("total_cost_usd"), (int, float)) or isinstance(j.get("total_cost_usd"), bool):
        errs.append("no_cost")
    if not bm:
        errs.append("no_modelUsage")
    if o["handoff_mode"] == "missing":
        errs.append("handoff_missing")
    r = {k: j.get(k) for k in ("total_cost_usd", "usage", "modelUsage", "duration_ms", "num_turns", "is_error")}
    r.update({k: o[k] for k in ("startup_tokens", "peak_context_tokens", "final_context_tokens", "cache_first", "handoff_mode", "handoff_chars",
                                "handoff_tokens_est", "ack_chars", "tool_calls", "tool_errors", "subagents")})
    r.update({"tokens_by_model": bm, "total_processed": total, "orchestrator_tokens": orch, "worker_tokens": worker, "worker_tokens_src": src,
              "retries_errors": o["tool_errors"], "escalations": "N/A", "telemetry_valid": not errs, "telemetry_errors": errs})
    return r, j, o


def collect(ev, fp, fx, d, bench=B):
    """Eventos -> campos del registro + chequeo. Cualquier excepcion = error del collector (el caller detiene el batch)."""
    r, j, o = fields(ev, fp.get("model"))
    open(os.path.join(d, "out.txt"), "w").write(str(j.get("result", "")))
    if o["startup_tokens"] is None:  # json simple: valido solo si hubo un unico request
        it = (j.get("usage") or {}).get("iterations") or []
        if j.get("num_turns") == 1 and it:
            r["startup_tokens"] = _ctx(it[0])
    seen = list(o["agents_available"] or []) + o["agent_types_used"]
    reasons = ["observed %s" % a for a in seen if str(a).startswith("aar:")] if fp["runtime"] == "original" else []
    fp.update({"agents_available": o["agents_available"], "skills_available": o["skills_available"], "agent_types_used": sorted(set(o["agent_types_used"]))})
    r.update({"fingerprint": fp, "contam_reasons": reasons})
    env = {**os.environ, "BENCH_DIR": bench}
    r["check_pass"] = subprocess.run(["bash", os.path.join(fx, "check.sh")], cwd=d, env=env, capture_output=True).returncode == 0
    return r


def run_child(cmd, cwd, env, timeout):
    """-> (rc, stdout, error). El hijo corre en su propio grupo para poder matarlo entero."""
    p = subprocess.Popen(cmd, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
    state["child"] = p
    try:
        out, _ = p.communicate(timeout=timeout)
        return p.returncode, out, "interrupted" if state["interrupted"] else None
    except subprocess.TimeoutExpired:
        kill(p)
        p.communicate()
        return None, "", "timeout"
    finally:
        state["child"] = None


def kill(p):
    try:
        os.killpg(p.pid, signal.SIGKILL)
    except OSError:
        pass


def on_sigint(*_):
    state["interrupted"] = True
    if state["child"]:
        kill(state["child"])


def names_for(cfgs, spec):
    out = []
    for n in spec.split(","):
        out += list(cfgs["configs"]) if n == "all" else cfgs["families"].get(n, [n])
    for n in out:
        if n not in cfgs["configs"]:
            sys.exit("config desconocida: " + n)
    return list(dict.fromkeys(out))


def prepare_repo(fx, d):
    if os.path.exists(os.path.join(fx, "gen.json")):
        subprocess.run([sys.executable, os.path.join(B, "fixtures", "gen_md.py"), "gen", fx, d], check=True)
    else:
        shutil.copytree(os.path.join(fx, "repo"), d, dirs_exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=d, check=True)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--task", required=True)
    ap.add_argument("--reps", type=int, default=1)
    ap.add_argument("--model")
    ap.add_argument("--effort")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--max-usd", type=float, default=2.0)
    ap.add_argument("--max-runs", type=int, default=10)
    ap.add_argument("--max-minutes", type=float, default=30)
    ap.add_argument("--timeout", type=int, default=600)
    ap.add_argument("--floor-usd", type=float, default=0.20, help="cota inferior por corrida; 0 desactiva la validacion")
    ap.add_argument("--format", choices=("stream-json", "json"), default="stream-json")
    ap.add_argument("--seed", type=int)
    ap.add_argument("--out-dir", default=os.path.join(B, "results"))
    a = ap.parse_args(argv)
    cfgs = json.load(open(os.path.join(B, "configs.json")))
    names = names_for(cfgs, a.config)
    fx = os.path.join(B, "fixtures", a.task)
    if not (os.path.isdir(os.path.join(fx, "repo")) or os.path.exists(os.path.join(fx, "gen.json"))):
        sys.exit("fixture desconocido: " + a.task)
    base = open(os.path.join(fx, "prompt.txt")).read().strip()
    plan = [(n, r) for n in names for r in range(1, a.reps + 1)]
    for bad, msg in ((a.max_usd <= 0, "--max-usd debe ser > 0"), (a.max_runs < 1 or a.max_minutes <= 0 or a.timeout < 1, "limites invalidos"),
                     (len(plan) > a.max_runs, "plan de %d corridas > --max-runs %d" % (len(plan), a.max_runs)),
                     (len(plan) * a.floor_usd > a.max_usd, "cota inferior %d x %.2f > --max-usd %.2f (usar --floor-usd 0 para saltear)" % (len(plan), a.floor_usd, a.max_usd))):
        if bad:
            print("rechazado: " + msg, file=sys.stderr)
            return 2
    seed = a.seed if a.seed is not None else random.randrange(1 << 30)
    random.Random(seed).shuffle(plan)
    print("plan: %d corridas, max-usd %.2f, max-minutes %g, timeout %ds, seed %d" % (len(plan), a.max_usd, a.max_minutes, a.timeout, seed))
    version = claude_version()
    items = []
    for n, r in plan:
        c = cfgs["configs"][n]
        model, effort = a.model or c.get("model") or cfgs["defaults"]["model"], a.effort or c.get("effort") or cfgs["defaults"]["effort"]
        items.append((n, r, c, model, effort, base + (" " + c["suffix"] if c.get("suffix") else ""), settings_for(cfgs, c), agents_for(c)))
    if a.dry_run:
        seen = set()
        for n, r, c, model, effort, p, st, ag in items:
            fp = fingerprint(n, c, model, effort, st, ag, n not in seen, version)
            seen.add(n)
            print("[%s rep%d] %s%s" % (n, r, "AAR_OFF=1 " if c["runtime"] == "off" else "", json.dumps(cmd_for(p, model, effort, st, ag, a.format, a.max_usd), ensure_ascii=False)))
            print("   fingerprint: " + json.dumps(fp))
        return 0
    os.makedirs(a.out_dir, exist_ok=True)
    ts = time.strftime("%Y%m%d-%H%M%S")
    out = open(os.path.join(a.out_dir, ts + ".jsonl"), "a", buffering=1)
    os.makedirs(os.path.join(a.out_dir, "raw"), exist_ok=True)

    def emit(rec):
        out.write(json.dumps(rec) + "\n")
        out.flush()

    state["interrupted"] = False
    old = signal.signal(signal.SIGINT, on_sigint), signal.signal(signal.SIGTERM, on_sigint)
    # AAR_HOME temporal: el state real no se toca
    rth = mktemp("rt-bench-home-")
    for f in ("policy.md", "config.json"):
        if os.path.exists(os.path.join(aar_home(), f)):
            shutil.copy(os.path.join(aar_home(), f), rth)
    spent, seen, stop = 0.0, set(), None
    deadline = time.time() + a.max_minutes * 60
    for n, r, c, model, effort, p, st, ag in items:
        left_usd, left_s = a.max_usd - spent, deadline - time.time()
        if state["interrupted"]:
            stop = "interrupted"
        elif left_usd <= 0:
            stop = "budget_exhausted"
        elif left_s <= 0:
            stop = "time_exhausted"
        if stop:
            break
        d = mktemp("rt-bench-")
        rec = {"config": n, "task": a.task, "rep": r}
        try:
            prepare_repo(fx, d)
            env = {**os.environ, "AAR_HOME": rth}
            env.pop("AAR_OFF", None)
            if c["runtime"] == "off":
                env["AAR_OFF"] = "1"
            fp = fingerprint(n, c, model, effort, st, ag, n not in seen, version)
            seen.add(n)
            rc, so, err = run_child(cmd_for(p, model, effort, st, ag, a.format, left_usd), d, env, min(a.timeout, left_s))
            rec["exit_code"] = rc
            ev = None
            if so:  # stream crudo: permite recomputar metricas sin re-correr (report.py --recompute)
                rec["raw"] = "raw/%s-%s-%s-r%d.jsonl" % (ts, n, a.task, r)
                open(os.path.join(a.out_dir, rec["raw"]), "w").write(so)
            if not err:
                try:
                    ev = parse_events(so)
                except ValueError as e:
                    err = "invalid_json: %s" % e
            if ev is not None:
                try:
                    rec.update(collect(ev, fp, fx, d))
                except Exception as e:  # error del collector: se registra y se detiene
                    err = "collector_error: %s: %s" % (type(e).__name__, e)
            cost = rec.get("total_cost_usd")
            cost = cost if isinstance(cost, (int, float)) and not isinstance(cost, bool) else None
            rec["total_cost_usd"] = cost  # None = UNKNOWN, nunca 0 por defecto
            spent += cost or 0
            if not err and cost is None:
                err = "cost_unknown"
            if not err and rec.get("telemetry_valid") is False:  # telemetria invalida: se registra y se detiene, como costo desconocido
                err = "telemetry_invalid: " + ",".join(rec.get("telemetry_errors") or [])
            if not err and rc != 0:
                err = "exit_code_%s" % rc
            if err:
                rec["error"] = err
            rec.setdefault("check_pass", False)
            rec["contaminated"] = bool(rec.get("contam_reasons"))
        except Exception as e:  # fallo del propio harness (git, fixture): tambien detiene
            err = rec["error"] = "harness_error: %s: %s" % (type(e).__name__, e)
        finally:
            emit(rec)
            shutil.rmtree(d, ignore_errors=True)
        print("%s rep%d pass=%s cost=%s%s" % (n, r, rec.get("check_pass"), rec.get("total_cost_usd"), " ERROR " + rec["error"] if err else ""))
        if err:
            stop = "interrupted" if err == "interrupted" else err.split(":")[0]
            break
    if stop:
        emit({"type": "stop", "reason": stop, "spent_usd_known": round(spent, 6)})
        print("detenido: %s (gasto medido %.4f USD)" % (stop, spent))
    shutil.rmtree(rth, ignore_errors=True)
    out.close()
    signal.signal(signal.SIGINT, old[0]); signal.signal(signal.SIGTERM, old[1])
    return STOP.get(stop, 1 if stop else 0)


if __name__ == "__main__":
    sys.exit(main())
