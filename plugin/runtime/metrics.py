#!/usr/bin/env python3
"""Token/cost/subagent metrics from native transcripts. Never prints prompts or responses.
Env: AAR_PROJECTS (default <config dir>/projects), AAR_HOME (see aarlib.aar_home). Used via `aar metrics`."""
import argparse, glob, json, os, re, shlex, sys, time
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import aarlib as A

KEYS = ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
SHORT = ("in", "out", "cache_read", "cache_write")
EXTRA = ("thinking_tokens", "cache_write_5m", "cache_write_1h")  # additive fields next to SHORT


def projects_dir():
    return os.environ.get("AAR_PROJECTS") or os.path.join(A.config_dir(), "projects")


def rt_home():
    return A.aar_home()


def lines(path):
    try:
        with open(path, encoding="utf-8") as f:
            for ln in f:
                try:
                    yield json.loads(ln)
                except ValueError:
                    pass
    except OSError:
        return


def assistant_msgs(path):
    """Dedupe by message.id (the last line wins). Returns a list of (ts, model, usage)."""
    out = {}
    for i, d in enumerate(lines(path)):
        if d.get("type") != "assistant":
            continue
        m = d.get("message") or {}
        u = m.get("usage")
        if not isinstance(u, dict):
            continue
        if m.get("model") == "<synthetic>" or not any(u.get(k) for k in KEYS):  # Claude Code's local error/interruption stubs: not a priced request
            continue
        out[m.get("id") or "noid-%d" % i] = (d.get("timestamp", ""), m.get("model") or "unknown", u)
    return list(out.values())


def tool_result_chars(path):
    res = {}
    for d in lines(path):
        c = (d.get("message") or {}).get("content")
        if d.get("type") != "user" or not isinstance(c, list):
            continue
        for b in c:
            if isinstance(b, dict) and b.get("type") == "tool_result":
                x = b.get("content")
                if isinstance(x, list):
                    n = sum(len(t.get("text", "")) for t in x if isinstance(t, dict))
                else:
                    n = len(x or "") if isinstance(x, str) else 0
                t0 = (x if isinstance(x, str) else " ".join(t.get("text", "") for t in x if isinstance(t, dict)) if isinstance(x, list) else "").lstrip()
                if t0.startswith(("Async agent launched", "This agent's report was delivered")):
                    n = -n  # negative = async ack (the report arrives elsewhere), never counted as the report
                res[b.get("tool_use_id")] = n
    return res


def async_reports(path):
    """agent_id -> chars of the real report that arrives as an attachment (queued_command) with agent-message from=<id>."""
    res = {}
    for d in lines(path):
        a = d.get("attachment") if d.get("type") == "attachment" else None
        pr = a.get("prompt") if isinstance(a, dict) else None
        if isinstance(pr, str):
            for aid in set(re.findall(r'agent-message from="([^"]+)"', pr)):
                res[aid] = res.get(aid, 0) + len(pr)  # shortcut: a prompt with several agents is counted whole for each one
    return res


def new():
    return dict(dict.fromkeys(SHORT + EXTRA, 0), cost_usd=0.0, efforts=[], seen=[])  # seen: optional fields present in at least one entry; absent = N/A, not 0


def handbacks(path):
    """Chars of every SubagentHandback call in an agent transcript: one per run; an agent may hand back more than once per run (and a resumed agent counts each time)."""
    out = []
    for d in lines(path):
        c = (d.get("message") or {}).get("content")
        for b in c if isinstance(c, list) else ():
            if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("name") == "SubagentHandback":
                i = b.get("input")
                out.append(len(str(i.get("message", ""))) if isinstance(i, dict) else 0)
    return out


def completion_notices(path):
    """agent id -> number of <task-notification> completions delivered to the main thread (one per finished run)."""
    res = {}
    for d in lines(path):
        a = d.get("attachment") if d.get("type") == "attachment" else None
        pr = a.get("prompt") if isinstance(a, dict) else None
        if isinstance(pr, str) and "<task-notification>" in pr:
            for aid in re.findall(r"<task-id>([^<]+)</task-id>", pr):
                res[aid] = res.get(aid, 0) + 1
    return res


def efforts(path):
    """model -> sorted effort values seen on assistant entries (effort / perTurnEffort fields)."""
    r = {}
    for d in lines(path):
        if d.get("type") == "assistant":
            for k in ("effort", "perTurnEffort"):
                if isinstance(d.get(k), str):
                    r.setdefault((d.get("message") or {}).get("model") or "unknown", set()).add(d[k])
    return {m: sorted(v) for m, v in r.items()}


def price_for(model, P):
    p = P.get(model)
    if p is None:
        p = next((P[k] for k in sorted(P, key=len, reverse=True) if k in model), None)  # "haiku" matches "claude-haiku-4-5"
    return p if isinstance(p, dict) else None  # "N/A" or any other non-dict value = no price


def msg_cost(model, u, P):
    """USD of ONE request at list price (ESTIMATE). None if a price or any rate is missing."""
    p = price_for(model, P)
    if not p:
        return None
    inp, out, cr = (u.get(k) or 0 for k in ("input_tokens", "output_tokens", "cache_read_input_tokens"))
    cw = u.get("cache_creation_input_tokens") or 0
    cc = u.get("cache_creation") if isinstance(u.get("cache_creation"), dict) else {}
    w5, w1 = cc.get("ephemeral_5m_input_tokens"), cc.get("ephemeral_1h_input_tokens")
    w5, w1 = (cw, 0) if w5 is None and w1 is None else (w5 or 0, w1 or 0)  # no breakdown: 5m rate
    if p.get("tier_over_100k") and inp + cr + cw > 100000:
        p = {**p, **p["tier_over_100k"]}
    try:
        return (inp * p["in"] + out * p["out"] + cr * p["cache_read"] + w5 * p["cache_write_5m"] + w1 * p["cache_write_1h"]) / 1e6
    except (KeyError, TypeError):
        return None


def tok(model, u, P):
    t = dict(zip(SHORT, (u.get(k) or 0 for k in KEYS)))
    t["cost_usd"] = msg_cost(model, u, P)
    cc = u.get("cache_creation") if isinstance(u.get("cache_creation"), dict) else {}
    w5, w1 = cc.get("ephemeral_5m_input_tokens"), cc.get("ephemeral_1h_input_tokens")
    t["cache_write_5m"], t["cache_write_1h"] = (t["cache_write"], 0) if w5 is None and w1 is None else (w5 or 0, w1 or 0)
    td = u.get("output_tokens_details")
    t["thinking_tokens"] = (td.get("thinking_tokens") or 0) if isinstance(td, dict) else 0
    t["efforts"] = []
    t["seen"] = (["thinking"] if isinstance(td, dict) and "thinking_tokens" in td else []) + (["cache_split"] if w5 is not None or w1 is not None else [])
    return t


def add(a, b):
    for k in SHORT:
        a[k] = a.get(k, 0) + b[k]
    for k in EXTRA:
        a[k] = a.get(k, 0) + b.get(k, 0)
    a["efforts"] = sorted(set(a.get("efforts", [])) | set(b.get("efforts", [])))
    a["seen"] = sorted(set(a.get("seen", [])) | set(b.get("seen", [])))
    if "cost_usd" in b:
        a["cost_usd"] = None if a.get("cost_usd", 0.0) is None or b["cost_usd"] is None else a.get("cost_usd", 0.0) + b["cost_usd"]


def analyze(main_path, P=None):
    P = prices() if P is None else P
    sid = os.path.basename(main_path)[:-6]
    main = assistant_msgs(main_path)
    results = tool_result_chars(main_path)
    reports = async_reports(main_path)
    notices = completion_notices(main_path)
    sdir = main_path[:-6] + "/subagents"
    agents = []
    for ap in sorted(glob.glob(sdir + "/agent-*.jsonl")):
        meta = {}
        try:
            with open(ap[:-6] + ".meta.json") as f:
                meta = json.load(f)
        except (OSError, ValueError):
            pass
        msgs = assistant_msgs(ap)
        hb = handbacks(ap)
        by_model = {}
        for _, mdl, u in msgs:
            add(by_model.setdefault(mdl, new()), tok(mdl, u, P))
        for mdl, ef in efforts(ap).items():
            by_model.setdefault(mdl, new())["efforts"] = ef
        chars = results.get(meta.get("toolUseId"))
        aid = os.path.basename(ap)[6:-6]
        mode = "sync"
        if chars is not None and chars < 0:  # async ack without a located report
            chars, mode = abs(chars), "async"
        if aid in reports:  # async: tool_result is only the ack; the real report arrives separately
            chars, mode = (chars or 0) + reports[aid], "async"
        agents.append({
            "id": aid, "handoff_mode": mode, "agentType": meta.get("agentType", "unknown"),
            "spawnDepth": meta.get("spawnDepth") or 0, "api_messages": len(msgs),
            "handbacks": len(hb), "handback_chars": sum(hb), "completion_notices": notices.get(aid, 0),
            "by_model": by_model, "handoff_chars": chars,
            "handoff_tokens_est": None if chars is None else round(chars / 4)})
    stamps = [t for t, _, _ in main if t] or [""]
    peak = max((sum(u.get(k) or 0 for k in KEYS[:1] + KEYS[2:]) for _, _, u in main), default=0)
    s = {"session": sid, "last_ts": max(stamps), "mtime": os.path.getmtime(main_path),
         "main_api_messages": len(main), "main_by_model": {}, "agents": agents, "main_peak_context": peak}
    for _, mdl, u in main:
        add(s["main_by_model"].setdefault(mdl, new()), tok(mdl, u, P))
    for mdl, ef in efforts(main_path).items():
        s["main_by_model"].setdefault(mdl, new())["efforts"] = ef
    sd = os.path.join(rt_home(), "state", sid)
    for name in ("state", "canary", "events", "outcome", "ctx"):
        try:
            with open(os.path.join(sd, name + ".json")) as f:
                s[name] = json.load(f)
        except (OSError, ValueError):
            pass
    return s


LG_KEYS = ("loop_repeats", "loop_advisories", "dup_reads", "output_filter_applied", "output_filter_bytes_saved")


# ---- routing: observacion pasiva del hilo principal (solo conteos y rutas relativas; nunca contenido) ----
DELEG = ("Agent", "Task")
EDITS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
READERS = ("cat", "head", "tail", "sed", "less", "nl", "bat")
SEG = re.compile(r"\|\||&&|[;|\n]")
REDIR = re.compile(r"(?<![<>])\d*>[>|]?(?![&>])\s*([^\s;|&<>()]+)")


def base(t):
    return str(t or "").split(":")[-1]


def rel(p, cwd):
    p = os.path.normpath(p if os.path.isabs(p) else os.path.join(cwd or "", p))
    for root, pre in ((cwd, ""), (os.path.expanduser("~"), "~/")):
        if root and p.startswith(root.rstrip("/") + "/"):
            return pre + os.path.relpath(p, root)
    return "<ext>/" + os.path.basename(p)


def bash_paths(cmd):
    """(reads, writes) paths named by obvious cat/head/tail/sed readers and redirects. Heuristic."""
    reads = []
    for seg in SEG.split(cmd):
        try:
            w = shlex.split(seg)
        except ValueError:
            w = seg.split()
        while w and "=" in w[0]:
            w = w[1:]
        if w and os.path.basename(w[0]) in READERS:
            a = [x for x in w[1:] if not x.startswith("-") and not re.match(r"\d*[<>]", x) and re.search(r"\w", x) and not x.isdigit()]
            reads += a[1:] if os.path.basename(w[0]) == "sed" else a
    return reads, [m.group(1) for m in REDIR.finditer(cmd) if not m.group(1).startswith("/dev/")]


def result_text(b):
    x = b.get("content")
    return "".join(t.get("text", "") for t in x if isinstance(t, dict)) if isinstance(x, list) else x if isinstance(x, str) else ""


def events(path):
    """Ordered ('use', i, ts, name, input, id) / ('res', i, tool_use_id, text) / ('report', i, agent_id) / cwd, first ts."""
    ev, seen, seen_res, cwd, t0 = [], set(), set(), "", ""
    for i, d in enumerate(lines(path)):
        cwd = cwd or d.get("cwd") or ""
        t0 = t0 or d.get("timestamp") or ""
        c = (d.get("message") or {}).get("content")
        for b in c if isinstance(c, list) else ():
            if not isinstance(b, dict):
                continue
            if b.get("type") == "tool_use" and b.get("id") not in seen and isinstance(b.get("input"), dict):
                seen.add(b.get("id"))
                ev.append(("use", i, d.get("timestamp") or "", b.get("name"), b["input"], b.get("id")))
            elif b.get("type") == "tool_result" and not (b.get("tool_use_id") and b["tool_use_id"] in seen_res):  # a line repeated after resume/compaction must not count twice
                seen_res.add(b.get("tool_use_id"))
                ev.append(("res", i, b.get("tool_use_id"), result_text(b), bool(b.get("is_error"))))
        a = d.get("attachment") if d.get("type") == "attachment" else None
        pr = a.get("prompt") if isinstance(a, dict) else None
        if isinstance(pr, str):
            ev += [("report", i, aid) for aid in dict.fromkeys(re.findall(r'agent-message from="([^"]+)"', pr))]
    return ev, cwd, t0


def file_ops(ev, cwd):
    """[(i, 'r'|'w', relpath)] for Read/cat-like and Edit/Write/redirect operations."""
    ops = []
    for e in ev:
        if e[0] != "use":
            continue
        _, i, _, n, inp, _ = e
        if n == "Read" and inp.get("file_path"):
            ops.append((i, "r", rel(inp["file_path"], cwd)))
        elif n in EDITS and (inp.get("file_path") or inp.get("notebook_path")):
            ops.append((i, "w", rel(inp.get("file_path") or inp.get("notebook_path"), cwd)))
        elif n == "Bash" and isinstance(inp.get("command"), str):
            r, w = bash_paths(inp["command"])
            ops += [(i, "r", rel(x, cwd)) for x in r] + [(i, "w", rel(x, cwd)) for x in w]
    return ops


def secs(a, b):
    try:
        f = lambda t: datetime.fromisoformat(t.replace("Z", "+00:00")).timestamp()
        return round(f(a) - f(b), 1)
    except (ValueError, AttributeError):
        return None


def routing(main_path):
    sid = os.path.basename(main_path)[:-6]
    ev, cwd, t0 = events(main_path)
    reports = async_reports(main_path)
    uses = {e[5]: e for e in ev if e[0] == "use"}
    agents = {}
    for ap in sorted(glob.glob(main_path[:-6] + "/subagents/agent-*.jsonl")):
        aid = os.path.basename(ap)[6:-6]
        try:
            with open(ap[:-6] + ".meta.json") as f:
                meta = json.load(f)
        except (OSError, ValueError):
            meta = {}
        agents[aid] = (ap, meta if isinstance(meta, dict) else {})
    deleg = [e for e in ev if e[0] == "use" and e[3] in DELEG]
    first = deleg[0] if deleg else None
    async_ids = {m.get("toolUseId") for a, (_, m) in agents.items() if a in reports}
    # chronological pass: returns (handoffs), corrections after the first one, blocked edits
    returned, first_ret, corrections, blocked, reuse = set(), None, 0, 0, 0
    cont, sm_err = {}, 0  # continuations per original agent id (SendMessage resumedAgentId), failed SendMessage
    smc = {"resumed": 0, "queued": 0, "error": 0, "unknown": 0}
    status = A.load_json(os.path.join(rt_home(), "state", sid, "state.json"), {}).get("agent_status") or {}
    new_deleg = amb = 0
    ev_ids = set()
    for e in ev:
        if e[0] == "res":
            u = uses.get(e[2])
            if "hook error: Runtime" in e[3] or "hook error: AAR" in e[3]:
                blocked += 1
            if u and u[3] == "SendMessage":  # exact: resumed = success+resumedAgentId; queued = accepted, delivery NOT confirmed
                try:
                    ack = json.loads(e[3])
                except ValueError:
                    ack = None
                if e[4] or isinstance(ack, dict) and ack.get("success") is False:
                    smc["error"] += 1; sm_err += 1  # sendmessage_failed = error only
                elif not isinstance(ack, dict) or ack.get("success") is not True:
                    smc["unknown"] += 1
                elif ack.get("resumedAgentId"):
                    rid = str(ack["resumedAgentId"])
                    smc["resumed"] += 1; reuse += 1
                    cont[rid] = cont.get(rid, 0) + 1
                    st_ = str(status.get(rid) or "NONE")
                    own = base(agents.get(rid, (0, {}))[1].get("agentType")) in ("implementer", "worker")
                    if st_ in ("PARTIAL", "REWORK"):
                        if own and rid not in ev_ids:
                            ev_ids.add(rid)  # at most one per agent; final recorded status, not temporal order
                    elif st_ == "NONE":
                        amb += 1  # no recorded status: cannot tell rework from a plain continuation
                else:
                    smc["queued"] += 1
            if u and u[3] in DELEG and u[5] not in async_ids and not u[4].get("run_in_background"):
                returned.add(base(u[4].get("subagent_type"))); first_ret = first_ret if first_ret is not None else e[1]
        elif e[0] == "report":
            m = agents.get(e[2], (0, {}))[1]
            u = uses.get(m.get("toolUseId"))
            returned.add(base(u[4].get("subagent_type") if u else m.get("agentType"))); first_ret = first_ret if first_ret is not None else e[1]
        elif e[0] == "use":
            sm = e[3] == "SendMessage" and str(e[4].get("to")) in agents
            if first_ret is not None and ((e[3] in DELEG and base(e[4].get("subagent_type")) in returned) or sm):
                corrections += 1
                if e[3] in DELEG:
                    new_deleg += 1
    # duplicate discovery: files the main thread read before delegating that a subagent reads again and never edits afterwards
    mops = file_ops(ev, cwd)
    dup = set()
    for aid, (ap, meta) in agents.items():
        u = uses.get(meta.get("toolUseId")) or first
        sev, scwd, _ = events(ap)
        sops = file_ops(sev, scwd or cwd)
        pre = {x for i, k, x in mops if k == "r" and u and i < u[1]}
        edited = {x for _, k, x in sops if k == "w"}  # a file the subagent edits must be read: necessary, not duplicate
        dup |= {x for _, k, x in sops if k == "r" and x in pre and x not in edited}
    results = tool_result_chars(main_path)
    hand = []
    for aid, (_, meta) in agents.items():
        ack = results.get(meta.get("toolUseId")); rep = reports.get(aid)
        is_ack = ack is not None and ack < 0
        ack = abs(ack) if ack is not None else None
        tot = (ack or 0) + (rep or 0)
        mode = "async" if rep or is_ack else "sync"
        hand.append({"agent": aid, "agentType": meta.get("agentType", "unknown"), "mode": mode, "continuations": cont.get(aid, 0),
                     "ack_chars": ack if mode == "async" else None, "report_chars": rep if mode == "async" else ack, "tokens_est": round(tot / 4)})
    ctx = [sum(u.get(k) or 0 for k in KEYS[:1] + KEYS[2:]) for _, _, u in assistant_msgs(main_path)]
    r = {"session": sid, "delegation_count": len(deleg), "new_worker_inits": len(agents), "worker_reuse": reuse, "sendmessage_failed": sm_err, "continuations": cont, "sendmessage": smc,
         "continuation_count": smc["resumed"], "new_delegations": new_deleg, "messages_to_active_agents": smc["queued"],
         "corrections_evidenced": len(ev_ids), "continuations_ambiguous": amb,
         "time_to_first_delegation_s": secs(first[2], t0) if first else None,
         "ops_before_first_delegation": sum(1 for e in ev if e[0] == "use" and e[1] < first[1]) if first else None,
         "blocked_edit_attempts": blocked,
         "post_handoff_corrections": corrections,
         "duplicate_discovery_indicator": {"files": len(dup), "paths": sorted(dup)[:20]},
         "main_context": {"initial": ctx[0], "max": max(ctx), "final": ctx[-1]} if ctx else None,
         "handoffs": hand}
    sd = os.path.join(rt_home(), "state", sid)
    for name in ("events", "outcome"):
        try:
            with open(os.path.join(sd, name + ".json")) as f:
                r[name] = json.load(f)
        except (OSError, ValueError):
            pass
    r["labels"] = {"exact": "delegation_count/new_worker_inits/worker_reuse(SendMessage success+resumedAgentId)/time_to_first_delegation_s/ops_before_first_delegation/"
                            "blocked_edit_attempts/main_context/handoffs chars/events.enforcement_blocks/sendmessage{resumed,queued,error,unknown}(queued = accepted, not confirmed delivered)",
                   "heuristic": "corrections_evidenced (based on the agent's final recorded PARTIAL/REWORK status, not temporal order; implementer/worker agents, once per agent)/post_handoff_corrections (DEPRECATED: new delegations + SendMessage to known agents; a continuation is not an error; use corrections_evidenced)/duplicate_discovery_indicator/events.policy_violations/events.post_handoff_edits",
                   "estimate": "tokens_est = chars/4"}
    return r


def fmt_routing(rs):
    o = []
    for r in rs:
        c, d = r["main_context"], r["duplicate_discovery_indicator"]
        o.append("session %s outcome=%s" % (r["session"][:8], (r.get("outcome") or {}).get("outcome", "unmarked")))
        o.append("  delegations=%d new_workers=%d reuse=%d [exact] | t_first_deleg=%ss ops_before=%s [exact] | blocked_edits=%d [exact]" % (
            r["delegation_count"], r["new_worker_inits"], r["worker_reuse"], r["time_to_first_delegation_s"], r["ops_before_first_delegation"], r["blocked_edit_attempts"]))
        smc = r["sendmessage"]
        o.append("  sendmessage resumed=%d queued=%d error=%d unknown=%d [exact; queued = accepted, delivery not confirmed] | new_delegations=%d [heuristic] continuations_ambiguous=%d [no recorded status] corrections_evidenced=%d [heuristic: final recorded PARTIAL/REWORK of an implementer/worker]" % (
            smc["resumed"], smc["queued"], smc["error"], smc["unknown"], r["new_delegations"], r["continuations_ambiguous"], r["corrections_evidenced"]))
        o.append("  post_handoff_corrections=%d [heuristic, DEPRECATED: counts continuations too] | duplicate_discovery=%d files [heuristic: read earlier by the main thread and re-read by the subagent, which does not edit them]%s" % (
            r["post_handoff_corrections"], d["files"], "".join("\n    " + p for p in d["paths"])))
        o.append("  main context initial=%s max=%s final=%s [exact]" % ((c["initial"], c["max"], c["final"]) if c else ("N/A",) * 3))
        for h in r["handoffs"]:
            o.append("  handoff %s %s ack=%s report=%s chars (~%d tokens est)" % (h["agentType"], h["mode"], h["ack_chars"], h["report_chars"], h["tokens_est"]))
        if "events" in r:
            o.append("  events %s [enforcement_blocks exact; policy_violations/post_handoff_edits heuristic]" % json.dumps(r["events"]))
        if "outcome" in r:
            o.append("  manual outcome: %s %s" % (r["outcome"].get("outcome"), r["outcome"].get("note") or ""))
    return "\n".join(o)


def mark(sid, outcome, note):
    if not A.valid_sid(sid):
        raise SystemExit("invalid sid")
    sd = os.path.join(rt_home(), "state", sid)
    if not os.path.isdir(sd) and not glob.glob(os.path.join(projects_dir(), "*", sid + ".jsonl")):
        raise SystemExit("unknown session (no AAR state and no transcript): " + sid)
    os.makedirs(sd, mode=0o700, exist_ok=True)
    A.atomic_write(os.path.join(sd, "outcome.json"), json.dumps({"outcome": outcome, "note": (note or "")[:200], "ts": time.time()}))


def resolve(args, cwd=None):
    """-> (files, info). Explicit global scopes (--all/--today/--week) as before; otherwise ONE session via aarlib.resolve_session (never the global newest)."""
    files = glob.glob(os.path.join(projects_dir(), "*", "*.jsonl"))
    files.sort(key=os.path.getmtime, reverse=True)
    if getattr(args, "all", 0):
        return files, {"scope": "all", "sessions": len(files)}
    if getattr(args, "today", 0) or getattr(args, "week", 0):
        lim = datetime.now() - (timedelta(days=7) if args.week else timedelta(0))
        if args.today:
            lim = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
        fs = [p for p in files if datetime.fromtimestamp(os.path.getmtime(p)) >= lim]
        return fs, {"scope": "week" if args.week else "today", "sessions": len(fs)}
    by = lambda sid: [p for p in files if os.path.basename(p) == sid + ".jsonl"]
    cands = lambda: [os.path.basename(p)[:-6] for d in A.project_dirs(projects_dir(), cwd or os.getcwd()) for p in glob.glob(os.path.join(d, "*.jsonl"))]
    r = A.resolve_session(getattr(args, "session", None), lambda sid: bool(by(sid)), cands)
    return (by(r["sid"])[:1] if r["sid"] else []), dict(r, scope="session")


def select(args):
    return resolve(args)[0]


def prices():
    return A.load_config()[0].get("prices_usd_per_mtok") or {}


def csum(xs):
    return None if not xs or None in xs else sum(xs)


def aggregate(sessions):
    P = prices()
    models, types, hand, main = {}, {}, [], new()
    for s in sessions:
        for mdl, t in s["main_by_model"].items():
            add(models.setdefault(mdl, new()), t)
            add(main, t)
        for a in s["agents"]:
            for mdl, t in a["by_model"].items():
                add(models.setdefault(mdl, new()), t)
            e = types.setdefault(a["agentType"], {"count": 0, "tokens": new(), "models": set(), "max_spawnDepth": 0,
                                                  "handoff_chars": 0, "handoff_tokens_est": 0, "handbacks": 0})
            e["count"] += 1
            e["handbacks"] += a.get("handbacks", 0)
            e["max_spawnDepth"] = max(e["max_spawnDepth"], a["spawnDepth"])
            for mdl, t in a["by_model"].items():
                add(e["tokens"], t)
                e["models"].add(mdl)
            if a["handoff_chars"] is not None:
                e["handoff_chars"] += a["handoff_chars"]
                e["handoff_tokens_est"] += a["handoff_tokens_est"]
                hand.append({"agentType": a["agentType"], "mode": a["handoff_mode"], "chars": a["handoff_chars"], "tokens_est": a["handoff_tokens_est"]})
    mrows = {m: dict(t, price={k: price_for(m, P).get(k) for k in ("source", "date")} if price_for(m, P) else None) for m, t in sorted(models.items())}
    total = csum([t["cost_usd"] for t in models.values()])
    allt = new()
    for t in models.values():
        add(allt, t)
    den = allt["cache_read"] + allt["cache_write"] + allt["in"]
    nag = sum(len(s["agents"]) for s in sessions)
    return {
        "sessions": len(sessions), "session_ids": [s["session"] for s in sessions],
        "api_messages": sum(s["main_api_messages"] + sum(a["api_messages"] for a in s["agents"]) for s in sessions),
        "subagents": nag, "max_spawn_depth": max((a["spawnDepth"] for s in sessions for a in s["agents"]), default=0),
        "models": mrows, "total_cost_usd": None if total is None else round(total, 4),
        "main": main,  # main-thread tokens; "agents" = internal tokens of each subagent (separate from the handoff)
        "agents": {k: dict(v, models=sorted(v["models"])) for k, v in sorted(types.items())},
        "handoff": hand,
        "handbacks": sum(a.get("handbacks", 0) for s in sessions for a in s["agents"]),
        "handback_chars": sum(a.get("handback_chars", 0) for s in sessions for a in s["agents"]),
        "completion_notices": sum(a.get("completion_notices", 0) for s in sessions for a in s["agents"]),
        "main_peak_context_tokens": max((s["main_peak_context"] for s in sessions), default=0),
        "cache_hit_ratio": round(allt["cache_read"] / den, 4) if den else None,
        "per_session": [{"session": s["session"], **({"compactions": s["state"].get("compactions")} if "state" in s else {}),
                         **({"canary": s["canary"]} if "canary" in s else {}),
                         **({"events": s["events"]} if "events" in s else {}),
                         **({"outcome": s["outcome"]} if "outcome" in s else {}),
                         "loop_guard": {k: (s.get("events") or {}).get(k, "N/A") for k in LG_KEYS},
                         "rate_limits": {k: (s.get("ctx", {}).get("rate_limits") or {}).get(k, "N/A") if isinstance(s.get("ctx", {}).get("rate_limits"), dict) else "N/A" for k in ("five_hour", "seven_day")}}
                        for s in sessions if any(k in s for k in ("state", "canary", "events", "outcome", "ctx"))],
        "by_outcome": by_outcome(sessions),
        "labels": {"tokens/messages/peak_context/depth": "MEASURED", "cache_hit_ratio/totals": "DERIVED",
                   "cost": "ESTIMATE (precio de lista de API; no es consumo de suscripcion)",
                   "handoff_tokens_est": "ESTIMATE (chars/4); mode sync=tool_result, async=informe attachment + acuse"}}


def by_outcome(sessions):
    """Sessions grouped by manual outcome (mark). Observational: no control group, no causal claim."""
    g = {}
    for s in sessions:
        e = g.setdefault((s.get("outcome") or {}).get("outcome", "unmarked"),
                         {"sessions": 0, "subagents": 0, "peak_ctx_sum": 0, "enforcement_blocks": 0, "cost": []})
        e["sessions"] += 1
        e["subagents"] += len(s["agents"])
        e["peak_ctx_sum"] += s["main_peak_context"]
        e["enforcement_blocks"] += (s.get("events") or {}).get("enforcement_blocks", 0)
        e["cost"].append(csum([t["cost_usd"] for t in list(s["main_by_model"].values()) + [t for a in s["agents"] for t in a["by_model"].values()]]))
    return {k: {"sessions": e["sessions"], "avg_subagents": round(e["subagents"] / e["sessions"], 2),
                "avg_main_peak_context": round(e["peak_ctx_sum"] / e["sessions"]),
                "enforcement_blocks": e["enforcement_blocks"], "cost_usd_est": csum(e["cost"]) if e["cost"] and None not in e["cost"] else None,
                "note": "observational, no control group"} for k, e in sorted(g.items())}


def usd(c):
    return "N/A (price missing)" if c is None else "%.4f" % c


def fmt(r, view):
    o = ["sessions: %d [MEASURED]  API messages: %d [MEASURED]" % (r["sessions"], r["api_messages"]),
         "subagents: %d  max depth: %d [MEASURED]" % (r["subagents"], r["max_spawn_depth"]),
         "main context peak: %d tokens [MEASURED]" % r["main_peak_context_tokens"],
         "cache hit ratio: %s [DERIVED]" % r["cache_hit_ratio"],
         "total cost USD: %s [ESTIMATE: API list price, not subscription usage]" % usd(r["total_cost_usd"])]
    if view in ("summary", "summary_outcome", "models"):
        o.append("-- tokens per model [MEASURED] / cost [ESTIMATE list price]")
        for m, t in r["models"].items():
            o.append("  %s in=%d out=%d cache_read=%d cache_write=%d cost=%s price=%s" % (m, t["in"], t["out"], t["cache_read"], t["cache_write"], usd(t["cost_usd"]), json.dumps(t["price"])))
            sn = t.get("seen", [])
            o.append("    cache_write 5m=%s 1h=%s thinking_tokens=%s efforts=%s [MEASURED, N/A when the field is absent]" % (
                t["cache_write_5m"] if "cache_split" in sn else "N/A", t["cache_write_1h"] if "cache_split" in sn else "N/A",
                t["thinking_tokens"] if "thinking" in sn else "N/A", ",".join(t["efforts"]) or "N/A"))
    if view in ("summary", "summary_outcome", "agents"):
        m = r["main"]
        o.append("-- main thread: in=%d out=%d cr=%d cw=%d cost=%s [ESTIMATE]" % (m["in"], m["out"], m["cache_read"], m["cache_write"], usd(m["cost_usd"])))
        o.append("-- per agentType: internal tokens [MEASURED] vs handoff to the parent [ESTIMATE chars/4]")
        for k, v in r["agents"].items():
            t = v["tokens"]
            o.append("  %s n=%d models=%s maxDepth=%d internal: in=%d out=%d cr=%d cw=%d cost=%s | handoff=%d tokens (%d chars)" % (
                k, v["count"], ",".join(v["models"]), v["max_spawnDepth"], t["in"], t["out"], t["cache_read"], t["cache_write"], usd(t["cost_usd"]),
                v["handoff_tokens_est"], v["handoff_chars"]))
        o.append("-- hand-backs (SubagentHandback calls, one per run incl. resumed agents): %d; completion notices in the main thread: %d; hand-back message chars: %d (~%d tokens [ESTIMATE chars/4]) [MEASURED]" % (r["handbacks"], r["completion_notices"], r["handback_chars"], r["handback_chars"] // 4))
        if r["handoff"]:
            ch = [h["chars"] for h in r["handoff"]]
            md = {x: sum(1 for h in r["handoff"] if h["mode"] == x) for x in ("sync", "async")}
            o.append("-- handoff (sync=tool_result, async=attachment+ack; sync=%d async=%d): n=%d total=%d chars (~%d tokens) max=%d [ESTIMATE chars/4]" % (md["sync"], md["async"], len(ch), sum(ch), sum(ch) // 4, max(ch)))
    for p in r["per_session"]:
        o.append("  session %s compactions=%s canary=%s events=%s outcome=%s" % (p["session"][:8], p.get("compactions"), json.dumps(p.get("canary"))[:120] if "canary" in p else "N/A",
                 json.dumps(p.get("events")) if "events" in p else "N/A", (p.get("outcome") or {}).get("outcome", "unmarked")))
    for p in r["per_session"]:
        o.append("  session %s loop_guard=%s rate_limits=%s [MEASURED, N/A when absent]" % (p["session"][:8], json.dumps(p["loop_guard"]), json.dumps(p["rate_limits"])))
    if view == "summary_outcome":
        o.append("-- per manual outcome (observational, no control group: no causal claim) [MEASURED/ESTIMATE]")
        for k, v in r["by_outcome"].items():
            o.append("  %s sessions=%d avg_subagents=%s avg_peak_ctx=%d enforcement_blocks=%d cost=%s [ESTIMATE]" % (
                k, v["sessions"], v["avg_subagents"], v["avg_main_peak_context"], v["enforcement_blocks"], usd(v["cost_usd_est"])))
    return "\n".join(o)


# ---- efficiency feedback: per mechanism, from AAR_HOME/eff.json (aarlib.eff_bump) and the per-session hook counters ----
EFF_MECHS = ("output_filter", "run", "q", "fmt", "coach", "loop_guard", "learn")
EFF_FIELDS = ("eligible", "applied", "fallback", "recovered", "bytes_in", "bytes_out", "errors")


def efficiency():
    """{mechanism: counts + verdict}. Tolerant: missing/corrupt eff.json or keys count as 0 (a mechanism with no data shows zeros)."""
    R = rt_home()
    eff = A.load_json(os.path.join(R, "eff.json"), {})
    out = {m: dict.fromkeys(EFF_FIELDS, 0) for m in EFF_MECHS}
    for m, v in eff.items():
        if m.startswith("_"):  # bookkeeping (eff.json "_seen"), not a mechanism
            continue
        for k in EFF_FIELDS:
            n = v.get(k) if isinstance(v, dict) else None
            if isinstance(n, int) and not isinstance(n, bool):
                out.setdefault(m, dict.fromkeys(EFF_FIELDS, 0))[k] += n
    ev = dict.fromkeys(("loop_repeats", "loop_advisories", "dup_reads", "output_filter_applied", "output_filter_bytes_saved", "learn_injections", "coach"), 0)
    for sd in glob.glob(os.path.join(glob.escape(R), "state", "*")):
        e, st = A.load_json(os.path.join(sd, "events.json"), {}), A.load_json(os.path.join(sd, "state.json"), {})
        for k in ev:
            n = e.get(k)
            ev[k] += n if isinstance(n, int) and not isinstance(n, bool) else 0
        ev["coach"] += len(st["coach"]) if isinstance(st.get("coach"), dict) else 0
    o = out["output_filter"]  # the hook's own counters, unless eff.json already counts this mechanism
    if not o["applied"]:
        o["applied"] = o["eligible"] = ev["output_filter_applied"]
        o["bytes_saved"] = ev["output_filter_bytes_saved"]
    for m, a_, el in (("loop_guard", ev["loop_advisories"], ev["loop_repeats"] + ev["dup_reads"]), ("coach", ev["coach"], ev["coach"]),
                      ("learn", ev["learn_injections"], ev["learn_injections"])):
        if not out[m]["applied"]:
            out[m]["applied"], out[m]["eligible"] = a_, max(el, out[m]["eligible"])
    for m, v in out.items():
        a_, r = v["applied"], min(v["recovered"], v["applied"])  # a recovery without a recorded application cannot exceed 100%
        v["verdict"] = (f"consider disabling {m}: recovered {r} of {a_} applications ({round(100 * r / a_)}%)"
                        if a_ >= 5 and r * 100 > 30 * a_ else "ok" if a_ else "no data")
    return out


def fmt_efficiency(r):
    o = [f"{'mechanism':<14}{'eligible':>9}{'applied':>9}{'fallback':>9}{'recovered':>10}{'in->out bytes':>20}{'errors':>8}  verdict"]
    for m, v in r.items():
        b = f"{v['bytes_in']}->{v['bytes_out']}" if v["bytes_in"] or v["bytes_out"] else (f"saved {v['bytes_saved']}" if v.get("bytes_saved") else "-")
        o.append(f"{m:<14}{v['eligible']:>9}{v['applied']:>9}{v['fallback']:>9}{v['recovered']:>10}{b:>20}{v['errors']:>8}  {v['verdict']}")
    return "\n".join(o)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="aar metrics")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--last-session", action="store_true", help="the current session (same as no flag: CLAUDE_CODE_SESSION_ID or the only project session)")
    g.add_argument("--session")
    g.add_argument("--today", action="store_true")
    g.add_argument("--week", action="store_true")
    g.add_argument("--all", action="store_true")
    ap.add_argument("--models", action="store_true")
    ap.add_argument("--agents", action="store_true")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--routing", action="store_true")
    ap.add_argument("--summary", action="store_true")
    ap.add_argument("--efficiency", action="store_true", help="per-mechanism applied/recovered/bytes and disable recommendations")
    ap.add_argument("--mark", nargs=2, metavar=("SID", "OUTCOME"))
    ap.add_argument("--note")
    a = ap.parse_args(argv)
    if a.mark:
        if a.mark[1] not in ("success", "fail", "partial"):
            ap.error("OUTCOME: success|fail|partial")
        mark(a.mark[0], a.mark[1], a.note)
        return 0
    if a.efficiency:
        r = efficiency()
        print(json.dumps(r, indent=1) if a.json else fmt_efficiency(r))
        return 0
    files, info = resolve(a)
    print("scope=%s session=%s source=%s" % (info["scope"], os.path.basename(files[0])[:-6] if info["scope"] == "session" and files else info.get("sessions", "-"), info.get("source", "-")), file=sys.stderr)
    if not files:
        reason = info.get("reason") or "no sessions"
        if a.json:
            print(json.dumps({"available": False, "reason": reason, "candidates": info.get("candidates", [])}))
            return 0
        print(reason + (" (candidates: %s)" % ", ".join(info["candidates"]) if info.get("candidates") else ""), file=sys.stderr)
        return 1
    if a.routing and not a.json:
        print(fmt_routing([routing(p) for p in files]))
        return 0
    r = aggregate([analyze(p) for p in files])
    if a.json:
        r["routing"] = [routing(p) for p in files]
    print(json.dumps(r, indent=1) if a.json else fmt(r, "models" if a.models else "agents" if a.agents else "summary_outcome" if a.summary else "summary"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
