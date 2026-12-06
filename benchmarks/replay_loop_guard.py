#!/usr/bin/env python3
"""Replay the tool calls of local transcripts through the loop guard and the search coach (the hook's own decision functions)
offline. Prints sanitized aggregates only: counts and tool names; never a path, command or content.
Usage: python3 benchmarks/replay_loop_guard.py [PROJECTS_DIR]   (default ~/.claude/projects; read-only)
Proxies, not ground truth: a Read is "unchanged" when no Edit/Write targeted its path since the previous Read; the coach's `cat` rule
looks at the file's CURRENT size on this machine; a loop advisory is a likely false positive when an edit or a different result
follows it within FOLLOW calls of the same thread."""
import glob, hashlib, json, os, re, sys
from collections import Counter

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "plugin", "runtime"))
import aar_hook as H

FOLLOW = 10


def lines(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for ln in f:
                try:
                    yield json.loads(ln)
                except ValueError:
                    pass
    except OSError:
        return


def calls(path):
    """Ordered [{tn, ti, tr, error}] of one thread; None marks a compaction."""
    pend, out = {}, []
    for d in lines(path):
        if d.get("isCompactSummary") or (d.get("type") == "system" and d.get("subtype") == "compact_boundary"):
            out.append(None)
            continue
        c = (d.get("message") or {}).get("content")
        if not isinstance(c, list):
            continue
        for b in c:
            if not isinstance(b, dict):
                continue
            if b.get("type") == "tool_use" and isinstance(b.get("input"), dict):
                pend[b.get("id")] = {"tn": str(b.get("name")), "ti": b["input"], "tr": None, "error": None}
                out.append(pend[b.get("id")])
            elif b.get("type") == "tool_result" and b.get("tool_use_id") in pend:
                e = pend[b["tool_use_id"]]
                x = b.get("content")
                txt = x if isinstance(x, str) else " ".join(t.get("text", "") for t in x if isinstance(t, dict)) if isinstance(x, list) else ""
                tr = d.get("toolUseResult")
                if b.get("is_error"):
                    e["error"] = txt or "error"
                else:
                    e["tr"] = tr if isinstance(tr, (dict, list)) else (txt if tr is None else tr)
    return [e for e in out if e is None or e["tr"] is not None or e["error"] is not None]


def is_edit(e):
    return e["tn"] in H.EDIT_TOOLS or (e["tn"] == "Bash" and isinstance(e["ti"].get("command"), str)
                                       and any(x is None or not x.startswith("/dev/") for x, _, _ in H.bash_targets(e["ti"]["command"])))


def fp(e):
    tr = e["tr"]
    if isinstance(tr, dict):
        tr = {k: v for k, v in tr.items() if k not in ("durationMs", "durationSeconds", "duration_ms") and not (k.endswith("Ms") and isinstance(v, (int, float)) and not isinstance(v, bool))}
    r = str(e["error"]) if e["error"] is not None else json.dumps(tr, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256((e["tn"] + json.dumps(e["ti"], sort_keys=True, ensure_ascii=False, default=str)).encode()).hexdigest()[:12], hashlib.sha256(r.encode()).hexdigest()[:12]


def label(tn):
    return "mcp__*" if tn.startswith("mcp__") else tn


def thread(cs, ak, S, cwd, seen_coach):
    L, touched = {}, Counter()
    for i, e in enumerate(cs):
        if e is None:
            H.loop_compact(L)
            continue
        tn, ti = e["tn"], e["ti"]
        S["tool_calls"] += 1
        if tn == "Read" and str(ti.get("file_path", "")).endswith("policy-detail.md"):
            S["policy_detail_reads"] += 1
        tn_read = tn == "Read"
        S["read_calls"] += tn_read
        if tn in H.EDIT_TOOLS:
            H.edit_epoch_bump(L, tn, ti)
            touched[H.resolve(str(ti.get("file_path")), cwd)] += 1
        for k, _ in H.coach_pre(tn, ti, cwd):
            S["coach_" + k] += 1
            seen_coach.add(k)
        if e["error"] is None:
            for k, _ in H.coach_post(tn, ti, e["tr"]):
                S["coach_" + k] += 1
                seen_coach.add(k)
        if not (tn in H.LOOP_TOOLS or tn.startswith("mcp__")):
            continue
        if tn == "Bash":
            H.edit_epoch_bump(L, tn, ti)
        for kind, _ in H.loop_step(L, ak, tn, ti, e["tr"], cwd, "advisory", 3, error=e["error"], statf=lambda p: [touched[p], 0]):
            S[kind] += 1
            if kind == "loop_advisory":
                sg, rh = fp(e)
                out = "neither"
                for n in cs[i + 1:i + 1 + FOLLOW]:
                    if n is None:
                        continue
                    if is_edit(n):
                        out = "edit_followed"
                        break
                    if fp(n)[0] == sg and fp(n)[1] != rh:
                        out = "different_result_followed"
                        break
                S["advisory:%s:%s" % (label(tn), out)] += 1


def replay(root):
    S, per_pattern_sessions = Counter(), Counter()
    mains = sorted(glob.glob(os.path.join(root, "*", "*.jsonl")))
    for m in mains:
        S["sessions"] += 1
        seen = set()
        cwd = ""
        for d in lines(m):
            cwd = d.get("cwd") or ""
            if cwd:
                break
        thread(calls(m), "main", S, cwd, seen)
        for ap in sorted(glob.glob(m[:-6] + "/subagents/agent-*.jsonl")):
            S["threads"] += 1
            thread(calls(ap), os.path.basename(ap)[6:-6], S, cwd, seen)
        for k in seen:
            per_pattern_sessions[k] += 1
    return S, per_pattern_sessions


def fmt(S, ps):
    o = ["sessions: %d  agent threads: %d  tool calls: %d  Read calls: %d" % (S["sessions"], S["threads"], S["tool_calls"], S["read_calls"]),
         "Read calls of policy-detail.md: %d" % S["policy_detail_reads"],
         "loop guard (threshold 3, advisory mode): repeats seen: %d  would-fire loop advisories: %d" % (S["loop_repeat"], S["loop_advisory"]),
         "dup-read: duplicate unchanged reads: %d  would-fire dup-read advisories: %d" % (S["dup_read"], S["dup_read_advisory"])]
    adv = sorted((k.split(":")[1], k.split(":")[2], v) for k, v in S.items() if k.startswith("advisory:"))
    o.append("loop advisories by tool and what followed within %d calls (proxy for false positives: edit_followed / different_result_followed = likely benign):" % FOLLOW)
    o += ["  %s %s: %d" % a for a in adv] or ["  none"]
    pats = sorted(k[6:] for k in S if k.startswith("coach_") and k != "coach_")
    o.append("coach triggers (raw / sessions with at least one = would-fire once per session):")
    o += ["  %s: %d / %d" % (p, S["coach_" + p], ps[p]) for p in pats] or ["  none"]
    return "\n".join(o)


def main(argv=None):
    a = sys.argv[1:] if argv is None else argv
    root = a[0] if a else os.path.join(os.path.expanduser("~"), ".claude", "projects")
    S, ps = replay(root)
    print(fmt(S, ps))
    return 0


if __name__ == "__main__":
    sys.exit(main())
