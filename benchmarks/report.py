#!/usr/bin/env python3
"""Agrega R/bench/results/*.jsonl por (config, tarea). UNKNOWN = costo no medido (nunca se cuenta como 0)."""
import glob, json, os, sys

B = os.path.dirname(os.path.abspath(__file__))


def load(d):
    rows = []
    for p in sorted(glob.glob(os.path.join(d, "*.jsonl"))):
        rows += [json.loads(l) for l in open(p) if l.strip()]
    return [r for r in rows if "config" in r]  # fuera registros {"type":"stop"}


def tokens(r):
    if r.get("total_processed") is not None:  # modelUsage acumulado: input+output+cache_creation+cache_read
        return r["total_processed"]
    return sum((r.get("usage") or {}).get(k, 0) or 0 for k in ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))


def mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def fp(r, k):
    return (r.get("fingerprint") or {}).get(k)


def agg(rows):
    out = {}
    for r in rows:
        out.setdefault((r["config"], r["task"]), []).append(r)
    res = []
    for (c, t), rs in sorted(out.items()):
        ok = [r for r in rs if r.get("check_pass")]
        costs = [r.get("total_cost_usd") for r in rs]
        unknown = None in costs
        res.append({"config": c, "task": t, "n": len(rs), "success_rate": len(ok) / len(rs), "cost_unknown": unknown,
                    "cost_per_success": None if unknown or not ok else sum(costs) / len(ok),
                    "mean_tokens": sum(map(tokens, rs)) / len(rs),
                    "mean_duration_ms": sum(r.get("duration_ms") or 0 for r in rs) / len(rs),
                    "startup_tokens": mean([r.get("startup_tokens") for r in rs]),
                    "handoff_tokens_est": mean([r.get("handoff_tokens_est") for r in rs]),
                    "cold": sum(fp(r, "cache_condition") == "cold" for r in rs), "flags": flags(rs, rows),
                    "mean_cost": None if unknown else sum(costs) / len(rs),
                    "orch": mean([r.get("orchestrator_tokens") for r in rs]), "worker": mean([r.get("worker_tokens") for r in rs]),
                    "peak": mean([r.get("peak_context_tokens") for r in rs]),
                    "handoff_chars": mean([r.get("handoff_chars") for r in rs]),
                    "calls": mean([sum((r.get("tool_calls") or {}).values()) if r.get("tool_calls") is not None else None for r in rs]),
                    "errors": mean([r.get("retries_errors") for r in rs]),
                    "invalid": sum(r.get("telemetry_valid") is False for r in rs)})
    return res


def flags(rs, rows):
    """A0 (runtime original, plugin desactivado por --settings) solo es valido si no se observan agentes aar:* y su
    startup context es menor que el de A1 (mismo task/model/effort). Si no se puede verificar -> CONTAMINATED."""
    if fp(rs[0], "runtime") != "original":
        return []
    f = ["CONTAMINATED(observed aar:*)"] if any(r.get("contaminated") for r in rs) else []
    a0 = mean([r.get("startup_tokens") for r in rs])
    ref = mean([r.get("startup_tokens") for r in rows if fp(r, "runtime") == "off" and r["task"] == rs[0]["task"]
                and fp(r, "model") == fp(rs[0], "model") and fp(r, "effort") == fp(rs[0], "effort")])
    if a0 is None or ref is None:
        f.append("CONTAMINATED(unverified: sin startup A0/A1)")
    elif a0 >= ref * 0.99:
        f.append("CONTAMINATED(startup A0 %.0f >= A1 %.0f)" % (a0, ref))
    return f


def delta(a, b):
    """b - a, y en % de a."""
    if a is None or b is None:
        return None, None
    return b - a, (100 * (b - a) / a if a else None)


def compare(res, a="MD-direct", b="MD-delegate"):
    """MA(a) vs MB(b) por task. Contexto anadido = peak - startup del orquestador; overhead = worker tokens + handoff est."""
    by = {(r["config"], r["task"]): r for r in res}
    out = []
    for t in sorted({t for (c, t) in by if c in (a, b)}):
        x, y = by.get((a, t)), by.get((b, t))
        if not (x and y):
            continue
        ctx = lambda r: None if r["peak"] is None or r["startup_tokens"] is None else r["peak"] - r["startup_tokens"]
        ov = None if y["worker"] is None else y["worker"] + (y["handoff_tokens_est"] or 0)
        out.append({"task": t, "d_tokens": delta(x["mean_tokens"], y["mean_tokens"]), "d_cost": delta(x["mean_cost"], y["mean_cost"]),
                    "d_dur": delta(x["mean_duration_ms"], y["mean_duration_ms"]), "ctx_added": (ctx(x), ctx(y)), "overhead": ov})
    return out


def recompute(d):
    """Reparsea results/raw/* y sustituye los campos de telemetria de cada fila (no reescribe archivos)."""
    import run
    rows = load(d)
    for r in rows:
        if r.get("raw") and os.path.exists(os.path.join(d, r["raw"])):
            keep = {k: r[k] for k in ("check_pass", "fingerprint", "contam_reasons", "contaminated", "error") if k in r}
            r.update(run.fields(run.parse_events(open(os.path.join(d, r["raw"])).read()), (r.get("fingerprint") or {}).get("model"))[0])
            r.update(keep)
    return rows


def main():
    args = [x for x in sys.argv[1:] if x != "--recompute"]
    d = args[0] if args else os.path.join(B, "results")
    res = agg(recompute(d) if "--recompute" in sys.argv else load(d))
    print("costos = USD medidos por el CLI (list price de API; no es consumo de suscripcion). UNKNOWN = sin medicion.")
    print("tokens = total_processed [MEASURED] = input+output+cache_creation+cache_read (modelUsage acumulado). handoff_tok = chars/4 [ESTIMATE]. cache cold/warm = observed.")
    print("%-12s %-12s %3s %6s %12s %9s %9s %9s %8s %8s %8s %8s %6s %5s %4s %4s  %s" % ("cfg", "task", "n", "succ", "usd/success", "tokens", "orch_tok", "worker_tk", "dur_ms", "startup", "peak", "handoff", "calls", "err", "cold", "inv", "flags"))
    f = lambda v: "-" if v is None else "%.0f" % v
    for r in res:
        cps = "UNKNOWN" if r["cost_unknown"] else "N/A" if r["cost_per_success"] is None else "%.4f" % r["cost_per_success"]
        print("%-12s %-12s %3d %5.0f%% %12s %9.0f %9s %9s %8.0f %8s %8s %8s %6s %5s %4d %4d  %s" % (r["config"], r["task"], r["n"], r["success_rate"] * 100, cps, r["mean_tokens"],
              f(r["orch"]), f(r["worker"]), r["mean_duration_ms"], f(r["startup_tokens"]), f(r["peak"]), f(r["handoff_tokens_est"]), f(r["calls"]), f(r["errors"]), r["cold"], r["invalid"], " ".join(r["flags"])))
    p = lambda v: "-" if v[0] is None else "%+.4g" % v[0] + ("" if v[1] is None else " (%+.1f%%)" % v[1])
    for c in compare(res):
        print("MD-delegate vs MD-direct [%s]: d_tokens %s | d_cost %s | d_dur_ms %s | ctx_added direct/delegate %s/%s | overhead (worker+handoff) %s"
              % (c["task"], p(c["d_tokens"]), p(c["d_cost"]), p(c["d_dur"]), f(c["ctx_added"][0]), f(c["ctx_added"][1]), f(c["overhead"])))


if __name__ == "__main__":
    main()
