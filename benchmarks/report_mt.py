#!/usr/bin/env python3
"""Reporte multi-turno MA (MD-direct) vs MB (MD-delegate): tabla por corrida x turno, acumulados por turno y crossover.
Uso: report_mt.py [results_dir] [--json] [--recompute]   (--recompute reparsea results/raw/* con run_mt.turn_metrics: deltas del acumulado + checker v2; sem v1>v2)
Determinista: mismas filas -> misma salida (sin timestamps, orden sorted). Solo cuentan para comparar las corridas COMPLETAS (4 turnos).
UNKNOWN = costo no medido (nunca 0)."""
import glob, json, os, sys

B = os.path.dirname(os.path.abspath(__file__))
A_ARM, B_ARM = "MD-direct", "MD-delegate"
SIZES = {"s": 0, "m": 1, "l": 2}


def load(d):
    rows = []
    for p in sorted(glob.glob(os.path.join(d, "mt-*.jsonl"))):
        rows += [json.loads(l) for l in open(p) if l.strip()]
    return [r for r in rows if r.get("type") == "turn"]


def recompute(rows, d):
    """Reparsea results/raw con el checker y la contabilidad vigentes: costo/tokens por turno = delta del acumulado de sesion, semantic v2.
    Conserva el score original en sem_v1 / strict_v1 (el original queda en el jsonl; esto solo corrige en memoria)."""
    import run, run_mt, gen_mt
    cfgs = json.load(open(os.path.join(B, "configs.json")))
    turns, ctx, cum = {}, {}, {}
    for r in sorted(rows, key=lambda r: (r["run_id"], r["turn"])):
        p = os.path.join(d, r.get("raw") or "-")
        if not os.path.exists(p):
            cum[r["run_id"]] = None
            continue
        tj = turns.setdefault(r["size"], json.load(open(os.path.join(B, "fixtures", "mt-" + r["size"], "turns.json")))["turns"])
        fp = r.get("fingerprint") or {}
        m = run_mt.turn_metrics(run.parse_events(open(p).read()), fp.get("model"), tj[r["turn"]], r["turn"], cfgs["configs"][r["arm"]].get("suffix") or "", ctx.get(r["run_id"]), cum.get(r["run_id"]))
        ctx[r["run_id"]], cum[r["run_id"]] = m[2] if m[2] is not None else ctx.get(r["run_id"]), m[0]["cum_usage"]
        keep = {k: r[k] for k in ("wall_s", "error", "resumed_from", "raw", "fingerprint", "spent_batch_usd") if k in r}
        old = {"sem_v1": r.get("semantic"), "strict_v1": r.get("strict"), "cost_turn_v1": r.get("cost_turn", r.get("total_cost_usd"))}
        r.update(m[0]); r.update(keep); r.update(old)
        r["cost_turn"] = r["total_cost_usd"]
        r.pop("cost_cum", None); r.pop("tokens_cum", None)
    return rows


def runs(rows):
    by = {}
    for r in rows:
        by.setdefault(r["run_id"], []).append(r)
    out = {}
    for k, v in by.items():
        v = sorted(v, key=lambda r: r["turn"])
        c = 0.0
        for r in v:  # acumulado recomputado desde el costo por turno (None = UNKNOWN contagia)
            ct = r.get("cost_turn", r.get("total_cost_usd"))
            c = None if c is None or ct is None else c + ct
            r["_cum"] = c
        t = 0
        for r in v:
            t += r.get("total_processed") or 0
            r["_tok"] = t
        out[k] = v
    return out


def mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def agg(rows, nturns=4):
    """-> {(size, arm, turn): {...}} sobre corridas completas; n = corridas."""
    rs = {k: v for k, v in runs(rows).items() if [r["turn"] for r in v] == list(range(nturns)) and not any(r.get("error") for r in v)}
    cell = {}
    for v in rs.values():
        for r in v:
            cell.setdefault((r["size"], r["arm"], r["turn"]), []).append(r)
    out = {}
    for k, rr in sorted(cell.items(), key=lambda kv: (SIZES.get(kv[0][0], 9), kv[0][1], kv[0][2])):
        unk = lambda f: None if any(f(r) is None for r in rr) else sum(f(r) for r in rr) / len(rr)
        out[k] = {"n": len(rr), "cost_turn": unk(lambda r: r.get("cost_turn", r.get("total_cost_usd"))), "cost_cum": unk(lambda r: r["_cum"]), "tokens_turn": mean([r.get("total_processed") for r in rr]),
                  "tokens_cum": mean([r["_tok"] for r in rr]), "orch": mean([r.get("orchestrator_tokens") for r in rr]), "worker": mean([r.get("worker_tokens") for r in rr]),
                  "ctx": mean([r.get("orchestrator_context") for r in rr]), "growth": mean([r.get("context_growth") for r in rr]), "handoff_chars": mean([r.get("handoff_chars") for r in rr]),
                  "tool_bytes": mean([r.get("tool_result_bytes") for r in rr]), "agent_calls": mean([r.get("agent_calls") for r in rr]),
                  "extra_discovery": mean([sum((r.get("additional_discovery") or {}).values()) for r in rr]), "semantic": mean([float(bool(r.get("semantic"))) for r in rr]),
                  "strict": mean([float(bool(r.get("strict"))) for r in rr]), "duration_ms": mean([r.get("duration_ms") for r in rr])}
    return out


def crossover(a, b):
    """Primer turno donde el acumulado de B <= el de A. -> turno | None (no hay) | 'UNKNOWN'."""
    if any(x is None for x in a + b):
        return "UNKNOWN"
    return next((t for t, (x, y) in enumerate(zip(a, b)) if y <= x), None)


def compare(ag, a=A_ARM, b=B_ARM):
    out = []
    for size in sorted({k[0] for k in ag}, key=lambda s: SIZES.get(s, 9)):
        ts = sorted({k[2] for k in ag if k[0] == size})
        if not all((size, x, t) in ag for x in (a, b) for t in ts):
            continue
        g = lambda arm, f: [ag[(size, arm, t)][f] for t in ts]
        d = lambda f: [None if x is None or y is None else y - x for x, y in zip(g(a, f), g(b, f))]
        out.append({"size": size, "turns": ts, "n": [ag[(size, a, 0)]["n"], ag[(size, b, 0)]["n"]], "d_cost_cum": d("cost_cum"), "d_tokens_cum": d("tokens_cum"), "d_ctx": d("ctx"),
                    "crossover_cost": crossover(g(a, "cost_cum"), g(b, "cost_cum")), "crossover_tokens": crossover(g(a, "tokens_cum"), g(b, "tokens_cum"))})
    return out


def f(v, p=0):
    return "UNKNOWN" if v == "UNKNOWN" else "-" if v is None else ("%.4f" % v if p == 4 else "%.0f" % v)


def render(rows):
    L = ["costos = USD medidos por el CLI (list price API); cost/tokens POR TURNO = acumulado de sesion del turno k - acumulado del k-1 (el result de un --resume es acumulado). UNKNOWN = sin medicion.",
         "sem: con --recompute, 'v1>v2' = score original > checker v2 (corregido tras ver la corrida s; posible sesgo, aplica igual a ambos brazos). tools = tool calls totales; extra = discovery adicional.",
         "ctx = contexto del orquestador (ultimo assistant del principal); growth = ctx - ctx del turno previo. Comparaciones: solo corridas completas y sin error.", "",
         "== corridas x turnos =="]
    L.append("%-3s %-12s %3s %2s %5s %6s %8s %8s %10s %10s %8s %8s %7s %8s %6s %5s %5s %7s %5s" % ("sz", "arm", "rep", "T", "sem", "strict", "cost", "cost_cum", "tokens", "tok_cum", "orch", "worker", "ctx", "growth", "hand_c", "toolB", "agent", "extra", "tools"))
    for k, v in sorted(runs(rows).items(), key=lambda kv: (SIZES.get(kv[1][0]["size"], 9), kv[1][0]["arm"], kv[1][0]["rep"])):
        for r in v:
            L.append("%-3s %-12s %3d %2d %5s %6s %8s %8s %10s %10s %8s %8s %7s %8s %6s %5s %5s %7s %5s%s" % (
                r["size"], r["arm"], r["rep"], r["turn"], ("%s>" % "Yn"[not r["sem_v1"]] if "sem_v1" in r else "") + ("Y" if r.get("semantic") else "n"), "Y" if r.get("strict") else "n", f(r.get("cost_turn", r.get("total_cost_usd")), 4), f(r["_cum"], 4), f(r.get("total_processed")), f(r["_tok"]),
                f(r.get("orchestrator_tokens")), f(r.get("worker_tokens")), f(r.get("orchestrator_context")), f(r.get("context_growth")), f(r.get("handoff_chars")), f(r.get("tool_result_bytes")),
                r.get("agent_calls", "-"), sum((r.get("additional_discovery") or {}).values()), sum((r.get("tool_calls") or {}).values()), "  ERROR " + r["error"] if r.get("error") else ""))
    ag = agg(rows)
    L += ["", "== acumulados por turno (media sobre corridas completas) =="]
    L.append("%-3s %-12s %2s %2s %8s %8s %10s %10s %8s %8s %7s %8s %5s %6s" % ("sz", "arm", "T", "n", "cost", "cost_cum", "tokens", "tok_cum", "orch", "worker", "ctx", "growth", "sem", "strict"))
    for (s, arm, t), v in ag.items():
        L.append("%-3s %-12s %2d %2d %8s %8s %10s %10s %8s %8s %7s %8s %5.2f %6.2f" % (s, arm, t, v["n"], f(v["cost_turn"], 4), f(v["cost_cum"], 4), f(v["tokens_turn"]), f(v["tokens_cum"]), f(v["orch"]), f(v["worker"]), f(v["ctx"]), f(v["growth"]), v["semantic"], v["strict"]))
    L += ["", "== %s (MB) - %s (MA) por tamano y turno; crossover = primer turno con acumulado MB <= MA ==" % (B_ARM, A_ARM)]
    for c in compare(ag):
        L.append("mt-%s n=%s: d_cost_cum %s | d_tokens_cum %s | d_ctx %s | crossover costo=%s tokens=%s" % (c["size"], c["n"], [f(x, 4) for x in c["d_cost_cum"]], [f(x) for x in c["d_tokens_cum"]], [f(x) for x in c["d_ctx"]],
                 "T%s" % c["crossover_cost"] if isinstance(c["crossover_cost"], int) else c["crossover_cost"] or "none", "T%s" % c["crossover_tokens"] if isinstance(c["crossover_tokens"], int) else c["crossover_tokens"] or "none"))
    return "\n".join(L)


def main():
    args = [x for x in sys.argv[1:] if not x.startswith("--")]
    d = args[0] if args else os.path.join(B, "results")
    rows = load(d)
    if "--recompute" in sys.argv:
        sys.path.insert(0, B); sys.path.insert(0, os.path.join(B, "fixtures"))
        rows = recompute(rows, d)
    if "--json" in sys.argv:
        ag = agg(rows)
        print(json.dumps({"agg": {"%s|%s|T%d" % k: v for k, v in ag.items()}, "compare": compare(ag)}, sort_keys=True, indent=1))
    else:
        print(render(rows))


if __name__ == "__main__":
    main()
