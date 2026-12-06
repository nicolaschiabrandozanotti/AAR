"""P03 metrics: stream-json (orchestrator) + subagent transcripts + runtime state -> one dict.

Everything here is derived offline from files, so it can be re-run on results/raw/p03/<run>/.
Phase tokens are APPROXIMATE: a message is assigned whole to one phase by the tools it calls.
"""
import glob, json, os, re

import run

WRITE_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
PLAN_TOOLS = {"TodoWrite", "TaskCreate", "TaskUpdate", "ExitPlanMode"}
AGENT_TOOLS = ("Agent", "Task")
BASH_TEST = re.compile(r"unittest|pytest|py\.test|\bruff\b|flake8|pylint|mypy|py_compile|\bblack\b|\btox\b")
BASH_WRITE = re.compile(r"sed\s+(-\w*i|--in-place)|\btee\b|(^|[\s;&|])(mv|cp|rm|mkdir|touch|patch)\s|(^|[^<>&\d])>>?\s*[^\s&]|git\s+(add|commit|apply|checkout|restore|stash|reset)|<<\s*['\"]?\w+")
PHASE_ORDER = ("review", "implementation", "validation", "planning", "discovery")
MODEL_RANK = (("haiku", 0), ("sonnet", 1), ("opus", 2))
EFFORT_RANK = {"low": 0, "medium": 1, "high": 2, "xhigh": 3, "max": 4}


def bash_writes(cmd):
    cmd = re.sub(r"\d*>&\d|\d*>\s*/dev/null", " ", cmd or "")
    return bool(BASH_WRITE.search(cmd))


def utokens(u):
    u = u or {}
    cc = u.get("cache_creation") if isinstance(u.get("cache_creation"), dict) else {}
    t = {"input": u.get("input_tokens") or 0, "output": u.get("output_tokens") or 0,
         "cache_creation": u.get("cache_creation_input_tokens") or 0, "cache_read": u.get("cache_read_input_tokens") or 0,
         "cache_creation_5m": cc.get("ephemeral_5m_input_tokens") or 0, "cache_creation_1h": cc.get("ephemeral_1h_input_tokens") or 0}
    t["processed"] = t["input"] + t["output"] + t["cache_creation"] + t["cache_read"]
    return t


def add_tokens(a, b):
    for k, v in b.items():
        a[k] = a.get(k, 0) + v
    return a


def actor_msgs(entries):
    """Assistant entries -> ordered messages deduped by message.id (usage of the LAST event wins; tool_use blocks are unioned)."""
    order, by = [], {}
    for e in entries:
        m = e.get("message") if isinstance(e.get("message"), dict) else {}
        if e.get("type") != "assistant" or not isinstance(m.get("usage"), dict):
            continue
        k = m.get("id") or "anon-%d" % len(order)
        if k not in by:
            by[k] = {"id": k, "usage": {}, "tools": [], "text": False, "model": m.get("model")}
            order.append(k)
        r = by[k]
        r["usage"] = m["usage"]
        r["model"] = m.get("model") or r["model"]
        for b in m.get("content") or []:
            if isinstance(b, dict) and b.get("type") == "tool_use" and all(b.get("id") != t["id"] for t in r["tools"]):
                r["tools"].append({"id": b.get("id"), "name": b.get("name"), "input": b.get("input") or {}})
            elif isinstance(b, dict) and b.get("type") == "text" and b.get("text"):
                r["text"] = True
    return [by[k] for k in order]


def actor_results(entries):
    """tool_use_id -> {"error": bool, "text": str} from user entries."""
    out = {}
    for e in entries:
        m = e.get("message") if isinstance(e.get("message"), dict) else {}
        if e.get("type") == "user" and isinstance(m.get("content"), list):
            for b in m["content"]:
                if isinstance(b, dict) and b.get("type") == "tool_result":
                    out[b.get("tool_use_id")] = {"error": bool(b.get("is_error")), "text": str(run._text(b.get("content")))}
    return out


def phase_of(tools, edited):
    cats = set()
    for t in tools:
        n, i = t["name"], t["input"]
        if n in AGENT_TOOLS:
            ty = str(i.get("subagent_type") or "general-purpose").lower()
            cats.add("review" if re.search("review|audit", ty) else "planning" if "plan" in ty
                     else "discovery" if re.search("scout|explore|search|discover", ty) else "implementation")
        elif n in WRITE_TOOLS:
            cats.add("implementation")
        elif n == "Bash":
            c = str(i.get("command") or "")
            cats.add("validation" if BASH_TEST.search(c) else "implementation" if bash_writes(c) else "validation" if edited else "discovery")
        elif n in PLAN_TOOLS:
            cats.add("planning")
        else:  # Read/Grep/Glob/LS/mcp: reading before the first edit is discovery, after it is checking
            cats.add("validation" if edited else "discovery")
    if not tools:
        return None if edited else "planning"
    return next(p for p in PHASE_ORDER if p in cats)


def made_edit(tools):
    return any(t["name"] in WRITE_TOOLS or (t["name"] == "Bash" and bash_writes(str(t["input"].get("command") or ""))) for t in tools)


def analyze_actor(msgs, results):
    """Per actor: phases, tool calls, errors/retries, agent calls (with 'direct discovery before delegating')."""
    ph, calls, agent_calls = {}, {}, []
    edited = direct = False
    seq = []
    unclass = 0
    for m in msgs:
        p = phase_of(m["tools"], edited)
        t = utokens(m["usage"])
        if p is None:
            unclass += 1
            p = "unattributed"
        d = ph.setdefault(p, {"messages": 0, "processed": 0, "output": 0})
        d["messages"] += 1; d["processed"] += t["processed"]; d["output"] += t["output"]
        for tl in m["tools"]:
            calls[tl["name"]] = calls.get(tl["name"], 0) + 1
            seq.append(tl)
            if tl["name"] in AGENT_TOOLS:
                i = tl["input"]
                agent_calls.append({"tool_use_id": tl["id"], "subagent_type": i.get("subagent_type") or "general-purpose",
                                    "model_param": i.get("model"), "effort_param": i.get("effort"),
                                    "description": str(i.get("description") or "")[:80], "direct_discovery_before": direct})
            elif tl["name"] in ("Read", "Grep", "Glob", "LS") or (tl["name"] == "Bash" and not bash_writes(str(tl["input"].get("command") or ""))):
                direct = True
        edited = edited or made_edit(m["tools"])
    errors = sum(1 for t in seq if results.get(t["id"], {}).get("error"))
    retries = sum(1 for a, b in zip(seq, seq[1:]) if results.get(a["id"], {}).get("error") and a["name"] == b["name"])
    return {"phases": ph, "tool_calls": calls, "tool_errors": errors, "retries": retries, "agent_calls": agent_calls,
            "unclassified": unclass, "ctx": [run._ctx(m["usage"]) for m in msgs]}


def load_jsonl(p):
    out = []
    for ln in open(p, errors="replace"):
        if ln.strip():
            try:
                out.append(json.loads(ln))
            except ValueError:
                pass
    return out


def load_subagents(d):
    """<session>/subagents/agent-<id>.jsonl (+ .meta.json) -> [{agent_id, meta, entries}]"""
    out = []
    for p in sorted(glob.glob(os.path.join(d, "agent-*.jsonl"))):
        aid = os.path.basename(p)[len("agent-"):-len(".jsonl")]
        mp = p[:-len(".jsonl")] + ".meta.json"
        meta = json.load(open(mp)) if os.path.exists(mp) else {}
        out.append({"agent_id": aid, "meta": meta, "entries": load_jsonl(p)})
    return out


def load_state(d):
    if not d or not os.path.isdir(d):
        return {"present": False}
    j = lambda n: json.load(open(os.path.join(d, n))) if os.path.exists(os.path.join(d, n)) else None
    ag = os.path.join(d, "agents.jsonl")
    return {"present": True, "agents": load_jsonl(ag) if os.path.exists(ag) else [], "canary": j("canary.json"),
            "state": j("state.json"), "budget": j("budget.json")}


def rank_model(s):
    s = str(s or "").lower()
    return next((r for k, r in MODEL_RANK if k in s), None)


def escalations(calls):
    """Same subagent_type relaunched with a higher model or effort than any previous launch of that type."""
    best, n = {}, 0
    for c in calls:
        ty, mr, er = c["subagent_type"], rank_model(c.get("model")), EFFORT_RANK.get(c.get("effort"))
        if ty in best:
            pm, pe = best[ty]
            if (mr is not None and pm is not None and mr > pm) or (er is not None and pe is not None and er > pe):
                n += 1
        old = best.get(ty, (None, None))
        best[ty] = (max([x for x in (mr, old[0]) if x is not None], default=None), max([x for x in (er, old[1]) if x is not None], default=None))
    return n


def handoffs(events, calls):
    ack, rep = {}, {}
    for e in events:
        m = e.get("message") if isinstance(e.get("message"), dict) else {}
        if e.get("type") == "user" and not e.get("parent_tool_use_id") and isinstance(m.get("content"), list):
            for b in m["content"]:
                if isinstance(b, dict) and b.get("type") == "tool_result":
                    ack[b.get("tool_use_id")] = str(run._text(b.get("content")))
        elif e.get("type") == "system" and e.get("subtype") == "task_notification" and isinstance(e.get("handback_report"), dict):
            rep[e.get("tool_use_id")] = len(e["handback_report"].get("text") or "")
    out = []
    for c in calls:
        i = c["tool_use_id"]
        a = ack.get(i)
        # a handback report wins: the ack text varies ("Async agent launched", "This agent's report was delivered...")
        mode = "async" if i in rep else "sync" if a and not a.lstrip().startswith(("Async agent launched", "This agent's report was delivered")) \
            else "missing"
        out.append({"tool_use_id": i, "subagent_type": c["subagent_type"], "mode": mode,
                    "report_chars": rep[i] if mode == "async" else len(a) if mode == "sync" else None, "ack_chars": len(a or "")})
    return out


def analyze(events, subs=(), state=None):
    """events: stream-json of the single turn. subs: load_subagents(). state: load_state()."""
    state = state or {"present": False}
    j = next((e for e in reversed(events) if e.get("type") == "result" or "total_cost_usd" in e), {})
    mu = j.get("modelUsage") if isinstance(j.get("modelUsage"), dict) else {}
    tbm = run.model_tokens(mu)  # single turn: modelUsage of the LAST result, not accumulated
    total = sum(run.processed(t) for t in tbm.values()) if tbm else None
    main_ev = [e for e in events if not e.get("parent_tool_use_id")]
    omsgs = actor_msgs(main_ev)
    orch = analyze_actor(omsgs, actor_results(main_ev))
    started = {e.get("task_id"): e for e in events if e.get("type") == "system" and e.get("subtype") == "task_started"}
    notif = {e.get("task_id"): e for e in events if e.get("type") == "system" and e.get("subtype") == "task_notification"}
    eff = {r.get("agent_id"): r.get("effort") for r in state.get("agents", [])}
    tool2agent = {s.get("tool_use_id"): a for a, s in started.items()}
    # orchestrator Agent calls enriched with observed agent id / effort
    for c in orch["agent_calls"]:
        aid = tool2agent.get(c["tool_use_id"])
        c["agent_id"], c["effort_observed"] = aid, eff.get(aid)
    agents, all_calls, merged = [], list(orch["agent_calls"]), {k: dict(v) for k, v in orch["phases"].items()}
    tools_total, errors, retries, compactions = dict(orch["tool_calls"]), orch["tool_errors"], orch["retries"], \
        sum(1 for e in events if e.get("subtype") == "compact_boundary")
    sub_tokens = {}
    seen = set()
    for s in subs:
        msgs = actor_msgs(s["entries"])
        a = analyze_actor(msgs, actor_results(s["entries"]))
        tk = {}
        for m in msgs:
            add_tokens(tk, utokens(m["usage"]))
        meta, aid = s["meta"], s["agent_id"]
        seen.add(aid)
        st = started.get(aid, {})
        agents.append({"agent_id": aid, "agent_type": meta.get("agentType") or st.get("subagent_type"),
                       "model": (msgs[-1]["model"] if msgs else None) or meta.get("model"), "model_meta": meta.get("model"),
                       "effort_observed": eff.get(aid), "depth": meta.get("spawnDepth", st.get("spawn_depth")),
                       "description": str(meta.get("description") or st.get("description") or "")[:80], "tool_use_id": meta.get("toolUseId"),
                       "messages": len(msgs), "tokens": tk, "tokens_src": "transcript", "finished": meta.get("finished")})
        for c in a["agent_calls"]:
            c["effort_observed"] = eff.get(tool2agent.get(c["tool_use_id"]))
        all_calls += a["agent_calls"]
        for k, v in a["phases"].items():
            d = merged.setdefault(k, {"messages": 0, "processed": 0, "output": 0})
            for f in d:
                d[f] += v[f]
        for k, v in a["tool_calls"].items():
            tools_total[k] = tools_total.get(k, 0) + v
            sub_tokens[k] = sub_tokens.get(k, 0) + v
        errors += a["tool_errors"]; retries += a["retries"]
        compactions += sum(1 for e in s["entries"] if e.get("subtype") == "compact_boundary" or e.get("isCompactSummary"))
    for aid, st in started.items():  # agents seen in the stream but without a transcript: only the notification total
        if aid not in seen:
            u = (notif.get(aid) or {}).get("usage") or {}
            agents.append({"agent_id": aid, "agent_type": st.get("subagent_type"), "model": None, "effort_observed": eff.get(aid),
                           "depth": st.get("spawn_depth"), "description": str(st.get("description") or "")[:80],
                           "tool_use_id": st.get("tool_use_id"), "messages": None, "tokens": {"processed": u.get("total_tokens")},
                           "tokens_src": "task_notification" if u else None, "finished": bool(notif.get(aid))})
    attributed = sum(v["processed"] for k, v in merged.items() if k != "unattributed")
    ctx = orch["ctx"]
    depths = [a["depth"] for a in agents if isinstance(a["depth"], int)]
    return {
        "total_cost_usd": j.get("total_cost_usd"), "tokens_by_model": tbm, "total_processed": total,
        "agents": agents, "n_agents": len(agents), "max_depth": max(depths, default=0),
        "orchestrator_context": {"initial": ctx[0] if ctx else None, "max": max(ctx) if ctx else None, "final": ctx[-1] if ctx else None},
        "handoffs": handoffs(events, orch["agent_calls"]),
        "tool_calls": {"orchestrator": orch["tool_calls"], "subagents": sub_tokens, "total": tools_total},
        "compactions": compactions, "tool_errors": errors, "retries": retries, "escalations": escalations(
            [{"subagent_type": c["subagent_type"], "model": c["model_param"], "effort": c.get("effort_param") or c.get("effort_observed")} for c in all_calls]),
        "phases": {"approximate": True, "by_phase": merged,
                   "unattributed_tokens": None if total is None else total - attributed,
                   "unclassified_messages": orch["unclassified"]},
        "router": {"agent_calls": [{k: c.get(k) for k in ("subagent_type", "model_param", "effort_param", "effort_observed", "description",
                                                          "direct_discovery_before")} for c in all_calls],
                   "any_direct_discovery_before_delegate": any(c["direct_discovery_before"] for c in orch["agent_calls"])},
        "state": {"present": state.get("present", False),
                  "canary": {k: v.get("status") for k, v in ((state.get("canary") or {}).get("checks") or {}).items()},
                  "state_json": state.get("state"), "agents_rows": len(state.get("agents", []))},
    }
