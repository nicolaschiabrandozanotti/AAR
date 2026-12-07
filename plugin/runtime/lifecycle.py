"""AAR context lifecycle: signals -> state/action -> deduplicated notice. Stdlib only, no subprocess, never raises into the hook.
The notice only recommends; it never runs /clear or /compact. Protocol deviations (handoff FORMAT/FAIL) are not context evidence."""
import json, re
import os
import sys
import time

import aarlib as A

STATES = ("HEALTHY", "MONITOR", "WARNING", "CRITICAL", "EXHAUSTED")
RANK = {"UNKNOWN": 0, "HEALTHY": 0, "MONITOR": 1, "WARNING": 2, "DEGRADED": 3, "CRITICAL": 3, "EXHAUSTED": 4}
DEF = {"cooldown_turns": 6, "cooldown_minutes": 20, "snooze_minutes": 30, "growth_window": 5}
ACTIVE_TTL = 1800  # same as the hook: a crashed agent leaves no SubagentStop
TAIL = 65536
CTX_FRESH = 600  # s: ctx.json older than this is ignored (no ts = legacy file, trusted)
CK_MAX_AGE = 7200  # s: an older checkpoint counts as absent
OWNERS = ("implementer", "worker")
LIFE = {"WARNING": 85}  # pct at which CRITICAL starts (statusline thresholds: 50/70/85/95)


def lc(cfg, k):
    v = (cfg.get("lifecycle") or {}).get(k) if isinstance(cfg, dict) else None
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else DEF[k]


def _tail_tokens(path):
    """Context tokens of the last request in the final <=64 KiB of the transcript, or None."""
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - TAIL))
            lines = f.read().splitlines()
    except (OSError, TypeError, ValueError):
        return None
    for line in reversed(lines):
        try:
            u = (json.loads(line).get("message") or {}).get("usage")
            if isinstance(u, dict):
                n = sum(int(u.get(k) or 0) for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
                if n > 0:  # zero/empty usage = synthetic record, not a real request
                    return n
        except (ValueError, TypeError, AttributeError):
            continue
    return None


def signals(sdir, d, st, cfg, cn=None, now=None):
    now = now or time.time()
    ctx = A.load_json(os.path.join(sdir, "ctx.json"), {})
    pct, tok = ctx.get("pct"), ctx.get("tokens")
    if isinstance(ctx.get("ts"), (int, float)) and now - ctx["ts"] > CTX_FRESH:  # statusline stopped publishing: do not trust it
        pct = tok = None
    if pct is None and tok is None and isinstance(d.get("transcript_path"), str):
        tok = _tail_tokens(d["transcript_path"])
    turn = st.get("turns", 0)
    if isinstance(tok, (int, float)):
        sm = [s for s in (st.get("lc_samples") or []) if isinstance(s, list) and len(s) == 2]
        if sm and sm[-1][0] == turn:
            sm[-1][1] = tok
        else:
            sm.append([turn, tok])
        st["lc_samples"] = sm = sm[-10:]
        w = sm[-int(lc(cfg, "growth_window")):]
        growth = (w[-1][1] - w[0][1]) / (w[-1][0] - w[0][0]) if len(w) >= 2 and w[-1][0] > w[0][0] else 0.0
    else:
        growth = 0.0
    cn = cn if isinstance(cn, dict) else A.load_json(os.path.join(sdir, "canary.json"), {})
    ch = cn.get("checks") if isinstance(cn.get("checks"), dict) else {}
    bad = [n for n in ("instruction", "compaction") if (ch.get(n) or {}).get("status") == "FAIL"]
    if (st.get("handoff_fails") or 0) >= 2:
        bad.append("handoff")
    ev = A.load_json(os.path.join(sdir, "events.json"), {})
    act = [v[0] for v in (st.get("active") or {}).values() if isinstance(v, list) and len(v) > 1 and now - v[1] <= ACTIVE_TTL]
    try:
        mt = os.path.getmtime(os.path.join(sdir, "checkpoint.md"))
        age = now - mt
        if age > CK_MAX_AGE or mt < (st.get("last_compact_ts") or 0):  # stale, or written before the last compaction
            age = None
    except OSError:
        age = None
    # shortcut: task_finished is not wired to any signal (evaluate reads sig.get("task_finished")), so prepare_clear fires only at compactions >= 1; wire it when a task-done signal exists
    return {"session": os.path.basename(os.path.normpath(sdir)), "pct": pct, "tokens": tok, "growth": growth, "compactions": st.get("compactions", 0),
            "canary_degraded": bad, "cache_cold": bool(st.get("cold_ts")),
            "loop_warnings": sum(ev.get(k, 0) for k in ("loop_repeats", "dup_reads", "loop_advisories")),
            "active_agents": act, "implementer_active": any(a.split(":")[-1] in OWNERS for a in act),
            "checkpoint_age_s": age, "protocol_format": st.get("protocol_fails", 0)}


def _base(sig, cfg):
    lvl, pct, tok = 0, sig.get("pct"), sig.get("tokens")
    a = cfg.get("abs_tokens") or {}
    if isinstance(pct, (int, float)):
        lvl = 4 if pct >= 95 else 3 if pct >= 85 else 2 if pct >= 70 else 1 if pct >= 50 else 0
    if isinstance(tok, (int, float)):
        lvl = max(lvl, 3 if tok >= a.get("critical", 400000) else 2 if tok >= a.get("warning", 250000) else 1 if tok >= a.get("monitor", 150000) else 0)
    return lvl


def _projects_critical(sig, cfg):
    tok, g, pct = sig.get("tokens"), sig.get("growth") or 0, sig.get("pct")
    if not isinstance(tok, (int, float)) or g <= 0:
        return False
    crit = (cfg.get("abs_tokens") or {}).get("critical", 400000)
    if isinstance(pct, (int, float)) and pct > 0:
        crit = min(crit, tok * LIFE["WARNING"] / pct)
    return tok + g * 5 >= crit


def evaluate(sig, cfg):
    """Pure. -> {state, reasons, action, notify, implementer_active}. Reasons carry no live numbers (they key the dedup)."""
    lvl, reasons = _base(sig, cfg), []
    comp, bad = sig.get("compactions") or 0, sig.get("canary_degraded") or []
    if lvl >= 1:
        reasons.append(f"context {STATES[lvl]}")
    if comp:
        reasons.append(f"{comp} compaction(s)")
    if lvl >= 2 and (sig.get("loop_warnings") or 0) >= 2:
        reasons.append("repeated tool loops")
    if sig.get("cache_cold") and lvl >= 1:
        reasons.append("cache cold")
    deg = (bool(bad) and (comp >= 1 or lvl >= 2)) or (lvl >= 2 and (sig.get("loop_warnings") or 0) >= 2)
    if bad:
        reasons.append("canary degraded: " + ",".join(bad) + ("" if deg else " (context not implicated)"))
    state = STATES[lvl]
    if lvl == 0 and sig.get("pct") is None and sig.get("tokens") is None:  # no usage data is not health
        state = "UNKNOWN"
        reasons.append("no context usage data")
    if lvl < 4 and deg:
        state = "DEGRADED"
    elif bad and lvl == 0:
        state = "MONITOR"
    proj = _projects_critical(sig, cfg)
    if proj and lvl >= 2:
        reasons.append("growth projects CRITICAL within 5 turns")
    no_ck = sig.get("checkpoint_age_s") is None
    if state == "WARNING" and no_ck:
        reasons.append("no checkpoint")
    notify = state in ("CRITICAL", "DEGRADED", "EXHAUSTED") or (state == "WARNING" and (proj or comp >= 1 or no_ck))
    if state == "EXHAUSTED":
        action = "preserve"
    elif state in ("CRITICAL", "DEGRADED"):
        action = "prepare_clear" if comp >= 1 or sig.get("task_finished") else "prepare_compact"
    else:
        action = "checkpoint" if state == "WARNING" else "none"
    return {"state": state, "reasons": reasons, "action": action, "notify": notify,
            "implementer_active": bool(sig.get("implementer_active"))}


def gate(dec, st, now, cfg, turn):
    """True if the notice should be shown now; records st['lc_last']. Only EXHAUSTED breaks snooze and implementer deferral."""
    rank = RANK[dec["state"]]
    if rank < 2:
        st.pop("lc_last", None)  # recovered: a later return to WARNING notifies again
    if not dec["notify"]:
        return False
    ex = dec["state"] == "EXHAUSTED"
    if not ex and (st.get("lc_snooze_until") or 0) > now:
        return False
    if not ex and dec.get("implementer_active"):
        return False
    last = st.get("lc_last") if isinstance(st.get("lc_last"), dict) else None
    if last:
        esc = rank > RANK.get(last.get("state"), -1) or bool(set(dec["reasons"]) - set(last.get("reasons") or ()))
        within = turn - last.get("turn", -10**9) < lc(cfg, "cooldown_turns") or now - last.get("ts", 0) < lc(cfg, "cooldown_minutes") * 60
        if not esc and within:
            return False
    st["lc_last"] = {"state": dec["state"], "action": dec["action"], "reasons": sorted(dec["reasons"]), "turn": turn, "ts": now}
    return True


L10N = {
    "en": {"ctx": "Context", "cmp": "Compactions", "health": "Health", "act": "Active implementations", "why": "Reason", "rec": "Recommended action", "none": "none",
           "a": {"none": "continue", "checkpoint": "write a checkpoint soon", "prepare_compact": "prepare a compact (handoff first)",
                 "prepare_clear": "prepare a clear (handoff first)", "preserve": "preserve the work now (handoff), then /clear (compact may fail or lose detail at this level)"}},
    "es": {"ctx": "Contexto", "cmp": "Compactaciones", "health": "Salud", "act": "Implementaciones activas", "why": "Motivo", "rec": "Acción recomendada", "none": "ninguna",
           "a": {"none": "continuar", "checkpoint": "escribir un checkpoint pronto", "prepare_compact": "preparar un compact (primero traspaso)",
                 "prepare_clear": "preparar un clear (primero traspaso)", "preserve": "preservar el trabajo ya (traspaso) y luego /clear (compact puede fallar o perder detalle en este nivel)"}},
}


def lang(cfg):
    v = (cfg.get("ux") or {}).get("lang", "auto") if isinstance(cfg, dict) else "auto"
    return v if v in L10N else "es" if (os.environ.get("LC_ALL") or os.environ.get("LANG") or "").startswith("es") else "en"


def render(dec, sig, lang="en"):
    t = L10N.get(lang) or L10N["en"]
    pct, tok = sig.get("pct"), sig.get("tokens")
    c = (f"{int(pct)}%" if pct is not None else "N/A") + (f" ({int(tok) // 1000}k tok)" if tok is not None else "")
    return "\n".join([
        f"AAR Context Warning - CTX {dec['state']}",
        f"{t['ctx']}: {c}",
        f"{t['cmp']}: {sig.get('compactions') or 0}",
        f"{t['health']}: {dec['state']}",
        f"{t['act']}: {', '.join(sig.get('active_agents') or ()) or t['none']}",
        f"{t['why']}: {'; '.join(dec['reasons']) or '-'}",
        f"{t['rec']}: {t['a'][dec['action']]}",
        "If the AskUserQuestion tool is available, ask once with options: "
        + ("Prepare compact (recommended), Prepare clear" if dec["action"] == "prepare_compact" else "Prepare clear (recommended), Prepare compact")
        + ", Remind me later, Continue working, "
        "Inspect details. Otherwise state the recommendation in one line and continue. Never run /clear or /compact yourself. "
        "Prepare = ask the user to type /aar:handoff (do not run handoff yourself with free-text flags); "
        f"Remind me later = `aar ux lifecycle snooze{' --session ' + sig['session'] if sig.get('session') else ''}`."])


def _session(R, write=False):
    import handoff
    import learn
    cwd = os.path.realpath(os.getcwd())
    return A.resolve_session(None, lambda x: os.path.isdir(os.path.join(R, "state", x)), lambda: [n for _, n in handoff.candidates(R, cwd, learn.project_root(cwd))], write)


def status(R, sid, now=None):
    now = now or time.time()
    sdir = os.path.join(R, "state", sid)
    cfg = A.load_config()[0]
    st = A.load_json(os.path.join(sdir, "state.json"), {})
    sig = signals(sdir, {}, st, cfg, now=now)  # st is a copy: nothing is written back
    dec = evaluate(sig, cfg)
    ch = (A.load_json(os.path.join(sdir, "canary.json"), {}).get("checks") or {})
    ch = {k: v for k, v in ch.items() if isinstance(v, dict)}
    nc = sorted(k for k, v in ch.items() if v.get("status") == "NOT_CHECKED")
    h = ch.get("handoff") or {}
    return {"session": sid, "context_health": dec["state"], "decision": dec, "signals": sig,
            "canary_coverage": {"checked": len(ch) - len(nc), "total": len(ch), "not_checked": nc},
            "protocol": {"format_deviations": sig["protocol_format"], "last_detail": h.get("detail", "") if h.get("status") == "FORMAT" else ""},
            "failures": sorted(k for k, v in ch.items() if v.get("status") == "FAIL"),
            "snoozed_until": st.get("lc_snooze_until")}


def snooze(R, sid, minutes):
    sdir = os.path.join(R, "state", sid)
    lk = A.FileLock(os.path.join(sdir, ".lock"), 2.0).acquire()
    try:
        if not lk.locked:
            return None
        p = os.path.join(sdir, "state.json")
        st = A.load_json(p, {})
        st["lc_snooze_until"] = time.time() + minutes * 60
        A.atomic_write(p, json.dumps(st))
        return st["lc_snooze_until"]
    finally:
        lk.release()


def main(argv):
    R = A.aar_home()
    a = list(argv)
    sub = a.pop(0) if a else "status"
    sid = None
    if "--session" in a:
        i = a.index("--session")
        want = a[i + 1] if i + 1 < len(a) else ""
        del a[i:i + 2]
        if not re.fullmatch(r"[0-9a-f-]{8,64}", want) or not os.path.isdir(os.path.join(R, "state", want)):
            print("--session: unknown or malformed session id", file=sys.stderr)
            return 2
        sid = want
    else:
        res = _session(R, write=sub == "snooze")
        sid = res["sid"]
        if not sid and res["candidates"]:
            print("%s (candidates: %s)" % (res["reason"], ", ".join(res["candidates"])), file=sys.stderr)
            if sub == "status" and "--json" in a:
                print(json.dumps({"available": False, "reason": res["reason"], "candidates": res["candidates"]}))
                return 0
            return 1
    if not sid:
        if sub == "status" and "--json" in a:
            print(json.dumps({"available": False, "reason": "no AAR session found for this workspace"}))
            return 0
        print("no AAR session found for this workspace", file=sys.stderr)
        return 1
    print("session=%s" % sid, file=sys.stderr)
    if sub == "status":
        s = status(R, sid)
        if "--json" in a:
            print(json.dumps(s, indent=1))
        else:
            print(f"session {sid}: {s['context_health']} ({'; '.join(s['decision']['reasons']) or 'no signals'}); "
                  f"canary {s['canary_coverage']['checked']}/{s['canary_coverage']['total']} checked; "
                  f"proto {s['protocol']['format_deviations']} fmt; failures: {', '.join(s['failures']) or 'none'}")
        return 0
    if sub == "snooze":
        try:
            m = float(a[0]) if a else float(lc(A.load_config()[0], "snooze_minutes"))
        except ValueError:
            print("usage: lifecycle snooze [MINUTES]", file=sys.stderr)
            return 2
        if not 1 <= m <= 1440:
            print("MINUTES must be 1..1440", file=sys.stderr)
            return 2
        until = snooze(R, sid, m)
        if until is None:
            print("state busy, try again", file=sys.stderr)
            return 1
        print(json.dumps({"session": sid, "snoozed_until": until, "minutes": m}))
        return 0
    print("usage: lifecycle status [--json] | snooze [MINUTES]", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
