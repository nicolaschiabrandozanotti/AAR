#!/usr/bin/env python3
"""AAR statusline: reads the Claude Code status JSON on stdin, prints one line. Fail-soft: never raises.
Also publishes the context level to AAR_HOME/state/<sid>/ctx.json for the hook (CTX notices)."""
import sys
sys.dont_write_bytecode = True  # never write __pycache__ into the (read-only or versioned) plugin dir
import json
import math
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import aarlib as A  # noqa: E402

NAMES = ("HEALTHY", "MONITOR", "WARNING", "CRITICAL", "EXHAUSTED")
WORST = ("FAIL", "STALE", "UNKNOWN", "PASS", "NOT_CHECKED")


def num(x):
    try:
        return None if isinstance(x, bool) or x in (None, "") else float(x)
    except (TypeError, ValueError):
        return None


def pct_int(x):
    n = num(x)
    return None if n is None else int(n)  # truncation, as the bash original did


def canary(ck, now):
    """(worst status, 'n/total', last ts, degraded) from canary.json; ('', '', 0, False) if unusable."""
    checks = ck.get("checks") if isinstance(ck, dict) else None
    rows = []
    if isinstance(checks, dict):
        for c in checks.values():
            if isinstance(c, dict):
                s = str(c.get("status") or "UNKNOWN")
                s = "PASS" if s == "FORMAT" else s  # FORMAT is a protocol deviation, not a canary failure; it goes stale like PASS
                ts = num(c.get("ts")) or 0
                rows.append((("STALE" if s == "PASS" and now - ts > 1800 else s), ts))
    if not rows:
        return "", "", 0, False
    worst = next((w for w in WORST if any(s == w for s, _ in rows)), "UNKNOWN")
    seen = [ts for s, ts in rows if s != "NOT_CHECKED"]
    st = lambda n: (checks.get(n) or {}).get("status") if isinstance(checks.get(n), dict) else ""
    deg = st("instruction") == "FAIL" or st("compaction") == "FAIL"  # missing data (UNKNOWN) never degrades
    return worst, f"{len(seen)}/{len(rows)}", math.floor(max(seen)) if seen else 0, deg


def wrapped(cmd, raw):
    """stdout of the user's own statusline command (configured, trusted), or ''."""
    if not cmd:
        return ""
    try:
        p = subprocess.run(cmd, shell=True, input=raw, capture_output=True, text=True, timeout=2)
        return p.stdout.strip() if p.returncode == 0 else ""
    except Exception:
        return ""


def render(raw, now=None):
    now = now or time.time()
    try:
        d = json.loads(raw)
        d = d if isinstance(d, dict) else {}
    except ValueError:
        d = {}
    cfg, _ = A.load_config()
    R = A.aar_home()
    sid = str(d.get("session_id") or "")
    sid = sid if A.valid_sid(sid) else ""
    model = str((d.get("model") or {}).get("display_name") or "N/A").upper()
    eff = str((d.get("effort") or {}).get("level") or "").upper()
    cw = d.get("context_window") or {}
    pct = num(cw.get("used_percentage"))
    u = cw.get("current_usage")
    tok = None
    if isinstance(u, dict):
        tok = sum(int(num(u.get(k)) or 0) for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
        tok = tok or None  # all zeros = no usage yet, not data (as lifecycle._tail_tokens)
    rl = d.get("rate_limits") or {}
    h5, d7 = (num((rl.get(k) or {}).get("used_percentage")) for k in ("five_hour", "seven_day"))
    tm, tw, tc = (cfg["abs_tokens"][k] for k in ("monitor", "warning", "critical"))
    lvl = 0
    if pct is not None:
        p = int(pct)
        lvl = 4 if p >= 95 else 3 if p >= 85 else 2 if p >= 70 else 1 if p >= 50 else 0
    if tok is not None:
        lvl = max(lvl, 3 if tok >= tc else 2 if tok >= tw else 1 if tok >= tm else 0)
    sd = os.path.join(R, "state", sid)
    cs = cnt = ""
    cts, deg, hf, enf, cmp_, pfmt = 0, False, 0, 0, 0, 0
    if sid and os.path.isdir(sd):
        cs, cnt, cts, deg = canary(A.load_json(os.path.join(sd, "canary.json"), {}), now)
        stt = A.load_json(os.path.join(sd, "state.json"), {})
        cmp_, hf, pfmt = stt.get("compactions") or 0, stt.get("handoff_fails") or 0, stt.get("protocol_fails") or 0
        enf = A.load_json(os.path.join(sd, "events.json"), {}).get("enforcement_blocks") or 0
    if sid and (pct is not None or tok is not None):
        try:
            os.makedirs(sd, mode=0o700, exist_ok=True)
            ctxd = {"state": NAMES[lvl], "pct": None if pct is None else int(pct), "tokens": tok, "ts": int(now)}
            prl = A.load_json(os.path.join(sd, "ctx.json"), {}).get("rate_limits")  # keep the last seen limits
            rls = {k: {f: v for f in ("used_percentage", "resets_at") if (v := (rl.get(k) or {}).get(f)) is not None}
                   for k in ("five_hour", "seven_day") if isinstance(rl.get(k), dict) and (rl[k] or {}).get("used_percentage") is not None}
            if rls or prl:
                ctxd["rate_limits"] = {**(prl if isinstance(prl, dict) else {}), **rls}
            A.atomic_write(os.path.join(sd, "ctx.json"), json.dumps(ctxd))
        except OSError:
            pass
    off = os.path.exists(os.path.join(R, "OFF"))
    # DEGRADED only from context signals: instruction FAIL (drift), compaction FAIL (summary lost the task id), handoff FAIL twice in a row (only with context evidence: a compaction or level >= WARNING).
    # Enforcement blocks (ENF) and other FAILs (scope) are not context degradation; a canary PASS never makes it healthier.
    disp = "AAR OFF" if off else "NO DATA" if pct is None and tok is None and not ((deg or hf >= 2) and cmp_ >= 1) else "DEGRADED" if (deg and (cmp_ >= 1 or lvl >= 2)) or (hf >= 2 and (cmp_ >= 1 or lvl >= 2)) else NAMES[lvl]
    head = model + (f"·{eff}" if eff else "")
    ctx = "CTX N/A" if pct is None else f"CTX {int(pct)}%" + (f" {tok // 1000}k" if tok is not None else "")
    line = f"{head} | {ctx} | {disp}"
    if cs:  # four distinct dimensions: coverage (+ worst only if STALE/UNKNOWN), protocol deviations, real failures; context health is CTX/state
        n, t = cnt.split("/")
        line += f" | canary {n}/{t} checked" + (f" {cs}" if cs in ("STALE", "UNKNOWN") else "") + (f" {int((now - cts) // 60)}m" if cts > 0 else "")
        if pfmt:
            line += f" | proto {pfmt} fmt"
        fails = [k for k, c in (A.load_json(os.path.join(sd, "canary.json"), {}).get("checks") or {}).items()
                 if isinstance(c, dict) and c.get("status") == "FAIL"]
        if fails:
            line += " | FAIL " + ",".join(fails)
    line += f" | CMP {cmp_}"
    if enf:
        line += f" | ENF {enf}"
    lim = " ".join(x for x in (h5 is not None and f"5H {int(h5)}%", d7 is not None and f"7D {int(d7)}%") if x)
    if lim:
        line += f" | {lim}"
    if lvl >= 2 and not off:
        line += " | CHECKPOINT ADVISED"
    pre = wrapped((cfg.get("statusline") or {}).get("wrap_command"), raw)
    return f"{pre} {line}" if pre else line


def main():
    try:
        sys.stdout.write(render(sys.stdin.read()) + "\n")
    except Exception:
        sys.stdout.write("AAR | statusline error\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
