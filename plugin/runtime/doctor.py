#!/usr/bin/env python3
"""`aar doctor context` (startup-context audit) and `aar doctor cache` (cache diagnosis). Read-only, stdlib only.
Prints only paths, sizes, counts and names: never file contents, MCP commands, env or URLs.
Labels: MEASURED (read from files), DERIVED (computed), ESTIMATE (bytes/4), INFERRED (heuristic cause)."""
import argparse, glob, json, os, re, shutil, subprocess, sys, time
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import aarlib as A
import metrics as M

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL_CAP = 1536
MIN_SESSIONS = 5
UNKNOWN = "unknown (system prompt / tool list change?)"


def is_ast_grep(exe):
    """True only if `exe --version` prints "ast-grep" (util-linux `sg` is a different tool)."""
    path = shutil.which(exe)
    if not path:
        return False
    try:
        r = subprocess.run([path, "--version"], capture_output=True, text=True, timeout=5, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return False
    return "ast-grep" in (r.stdout + r.stderr).lower()


def has_hooks(ip):
    """Plugin ships hooks: any hooks/*.json, or a `hooks` key in plugin.json at the root or in .claude-plugin/."""
    if glob.glob(os.path.join(ip, "hooks", "*.json")):
        return True
    for p in (os.path.join(ip, "plugin.json"), os.path.join(ip, ".claude-plugin", "plugin.json")):
        d = jload(p)
        if isinstance(d, dict) and "hooks" in d:
            return True
    return False


slug = A.slug


def session_for(cwd, sid=None):
    """(transcript path|None, resolution info) via the shared resolver; cwd and its main checkout (worktrees) are searched."""
    root = M.projects_dir()
    by = lambda x: glob.glob(os.path.join(root, "*", x + ".jsonl"))
    cands = lambda: [os.path.basename(p)[:-6] for d in A.project_dirs(root, cwd) for p in glob.glob(os.path.join(d, "*.jsonl"))]
    r = A.resolve_session(sid, lambda x: bool(by(x)), cands)
    return (by(r["sid"])[0] if r["sid"] else None), r


def memory_state(cwd, session_path):
    """present (MEMORY.md exists) | observed_in_use (the session transcript references the memory dir) | absent | unverifiable.
    Looked up under the cwd slug and the main-checkout slug: only memory/transcript dirs are shared, not the rest of the config."""
    root = M.projects_dir()
    if not os.path.isdir(root):
        return {"state": "unverifiable", "path": None, "bytes": None}
    mems = [os.path.join(root, slug(c), "memory") for c in dict.fromkeys((cwd, os.path.realpath(cwd), A.main_checkout(cwd), os.path.realpath(A.main_checkout(cwd))))]
    found = next((m for m in mems if os.path.isfile(os.path.join(m, "MEMORY.md"))), None)
    seen = False
    if session_path:
        txt = read(session_path) or ""
        seen = any(m + os.sep in txt or m + '/' in txt for m in mems)
    m = found or mems[-1]
    return {"state": "observed_in_use" if seen else "present" if found else "absent", "path": os.path.join(m, "MEMORY.md"), "bytes": size(os.path.join(m, "MEMORY.md"))}


def read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return None


def jload(path):
    t = read(path)
    try:
        return json.loads(t) if t else None
    except ValueError:
        return None


def size(path):
    try:
        return os.path.getsize(path)
    except OSError:
        return None


# ---- frontmatter ----
def parse_frontmatter(text):
    """Top-level `key: value` pairs of a leading --- block: plain, quoted and block scalars (> | >- |- ...). {} if absent/unterminated."""
    ls = (text or "").replace("\r\n", "\n").split("\n")
    if not ls or ls[0].strip() != "---":
        return {}
    try:
        end = next(i for i in range(1, len(ls)) if ls[i].strip() == "---")
    except StopIteration:
        return {}
    out, i, body = {}, 0, ls[1:end]
    while i < len(body):
        m = re.match(r"^([A-Za-z0-9_-]+)\s*:\s*(.*)$", body[i])
        i += 1
        if not m:
            continue
        key, val = m.group(1), m.group(2).strip()
        cont = []
        while i < len(body) and (body[i][:1] in (" ", "\t") or not body[i].strip()):
            cont.append(body[i].strip())
            i += 1
        while cont and not cont[-1]:
            cont.pop()
        if re.match(r"^[>|][+-]?\d*$", val):
            out[key] = ("\n" if val[0] == "|" else " ").join(cont)
            continue
        if val[:1] == "'" and val.endswith("'") and len(val) > 1:
            val = val[1:-1].replace("''", "'")
        elif val[:1] == '"' and val.endswith('"') and len(val) > 1:
            try:
                val = json.loads(val)
            except ValueError:
                val = val[1:-1]
        elif cont:
            val = " ".join([val] + [c for c in cont if c])
        out[key] = val
    return out


def desc_chars(path):
    fm = parse_frontmatter(read(path) or "")
    n = len(fm.get("description", "")) + len(fm.get("when_to_use", ""))
    return min(n, SKILL_CAP), fm.get("disable-model-invocation", "").lower() == "true"


def scan_dir(root):
    """Counts and capped description chars of a skills/agents/commands tree (a plugin root or a .claude dir)."""
    sk = sorted(glob.glob(os.path.join(root, "skills", "*", "SKILL.md")))
    ag = sorted(glob.glob(os.path.join(root, "agents", "*.md")))
    cm = sorted(glob.glob(os.path.join(root, "commands", "*.md")))
    chars, dmi = 0, 0
    for p in sk:
        c, d = desc_chars(p)
        chars, dmi = chars + c, dmi + d
    for p in ag + cm:
        chars += len(parse_frontmatter(read(p) or "").get("description", ""))
    return {"skills": len(sk), "agents": len(ag), "commands": len(cm), "description_chars": chars, "disable_model_invocation": dmi,
            "skill_names": [os.path.basename(os.path.dirname(p)) for p in sk], "agent_names": [os.path.basename(p)[:-3] for p in ag],
            "command_names": [os.path.basename(p)[:-3] for p in cm]}


# ---- context ----
def claude_md_files(cwd, cfg):
    out = []
    for p in (os.path.join(cfg, "CLAUDE.md"), os.path.join(cwd, "CLAUDE.md"), os.path.join(cwd, ".claude", "CLAUDE.md"), os.path.join(cwd, "CLAUDE.local.md")):
        t = read(p)
        if t is None:
            continue
        imps = []
        for m in re.finditer(r"(?:^|\s)@(\S+)", t):
            ip = os.path.expanduser(m.group(1))
            ip = ip if os.path.isabs(ip) else os.path.join(os.path.dirname(p), ip)
            if os.path.isfile(ip) and ip not in [i["path"] for i in imps]:  # one level only
                imps.append({"path": ip, "bytes": size(ip) or 0})
        b = len(t.encode("utf-8")) + sum(i["bytes"] for i in imps)
        out.append({"path": p, "bytes": b, "tokens_est": b // 4, "imports": imps, "_text": t})
    return out


def norm_lines(t):
    return {re.sub(r"\s+", " ", x).strip().lower() for x in t.splitlines() if len(x.strip()) >= 40}


def merged_settings(cwd, cfg):
    s = {"enabledPlugins": {}, "skillOverrides": {}}
    for p in (os.path.join(cfg, "settings.json"), os.path.join(cwd, ".claude", "settings.json"), os.path.join(cwd, ".claude", "settings.local.json")):
        d = jload(p)
        if isinstance(d, dict):
            for k in s:
                if isinstance(d.get(k), dict):
                    s[k].update(d[k])
    return s


def mcp_servers(cwd, cfg):
    names = []
    home_json = os.path.join(cfg, ".claude.json") if os.environ.get("CLAUDE_CONFIG_DIR") else os.path.join(os.path.expanduser("~"), ".claude.json")
    d = jload(home_json)
    if isinstance(d, dict):
        names += list((d.get("mcpServers") or {}) if isinstance(d.get("mcpServers"), dict) else [])
        pr = (d.get("projects") or {}).get(cwd) if isinstance(d.get("projects"), dict) else None
        if isinstance(pr, dict) and isinstance(pr.get("mcpServers"), dict):
            names += list(pr["mcpServers"])
    d = jload(os.path.join(cwd, ".mcp.json"))
    if isinstance(d, dict) and isinstance(d.get("mcpServers"), dict):
        names += list(d["mcpServers"])
    return sorted(set(names))


def usage(cwd, cfg, days):
    """Tool/skill/agent/command names seen in this cwd's transcripts of the last `days` days."""
    lim = time.time() - days * 86400
    files = [p for pd in A.project_dirs(M.projects_dir(), cwd) for p in glob.glob(os.path.join(pd, "*.jsonl")) if (os.path.getmtime(p) >= lim)]
    u = {"tools": {}, "skills": set(), "agents": set(), "commands": set(), "transcripts": len(files)}
    for p in files:
        for d in M.lines(p):
            c = (d.get("message") or {}).get("content")
            if isinstance(c, str):
                u["commands"].update(re.findall(r"<command-name>/?([^<\s]+)</command-name>", c))
            for b in c if isinstance(c, list) else ():
                if isinstance(b, dict) and b.get("type") == "tool_use":
                    n, i = str(b.get("name")), b.get("input") if isinstance(b.get("input"), dict) else {}
                    u["tools"][n] = u["tools"].get(n, 0) + 1
                    if n == "Skill" and i.get("skill"):
                        u["skills"].add(str(i["skill"]))
                    if n in ("Agent", "Task") and i.get("subagent_type"):
                        u["agents"].add(str(i["subagent_type"]))
    return u


def context_report(cwd, days=14):
    cwd = os.path.abspath(cwd)
    cfg = A.config_dir()
    mds = claude_md_files(cwd, cfg)
    seen, dup = {}, {}
    for f in mds:
        for ln in norm_lines(f["_text"]):
            seen.setdefault(ln, set()).add(f["path"])
    pol = read(os.path.join(HERE, "policy.md")) or ""
    seen_p = norm_lines(pol)
    for ln in seen_p:
        seen.setdefault(ln, set()).add("AAR policy.md")
    dup = {k: v for k, v in seen.items() if len(v) > 1}
    for f in mds:
        f.pop("_text")
    st = merged_settings(cwd, cfg)
    inst = (jload(os.path.join(cfg, "plugins", "installed_plugins.json")) or {}).get("plugins") or {}
    plugins, lsp = [], False
    for name, on in sorted(st["enabledPlugins"].items()):
        if on is not True:
            continue
        ent = inst.get(name)
        ip = (ent[-1] if isinstance(ent, list) and ent else ent or {}).get("installPath") if isinstance(ent, (list, dict)) else None
        if not ip or not os.path.isdir(ip):
            plugins.append({"name": name, "installed": False, "skills": 0, "agents": 0, "commands": 0, "description_chars": 0, "disable_model_invocation": 0, "_names": []})
            continue
        s = scan_dir(ip)
        pj = jload(os.path.join(ip, "plugin.json")) or jload(os.path.join(ip, ".claude-plugin", "plugin.json")) or {}
        has_lsp = bool(isinstance(pj, dict) and pj.get("lspServers")) or os.path.isfile(os.path.join(ip, ".lsp.json"))
        lsp = lsp or has_lsp
        opaque = has_hooks(ip) or os.path.isfile(os.path.join(ip, ".mcp.json")) or bool(isinstance(pj, dict) and pj.get("mcpServers"))
        plugins.append({"name": name, "installed": True, "lsp": has_lsp, "hooks_or_mcp": opaque, **{k: s[k] for k in ("skills", "agents", "commands", "description_chars", "disable_model_invocation")},
                        "_names": s["skill_names"] + s["agent_names"] + s["command_names"]})
    us = scan_dir(cfg)
    ps = scan_dir(os.path.join(cwd, ".claude"))
    mcp = mcp_servers(cwd, cfg)
    u = usage(cwd, cfg, days)
    used = lambda p: any(x.split(":")[0] == p["name"].split("@")[0] or x.split(":")[-1] in p["_names"] for x in u["skills"] | u["agents"] | u["commands"])
    cand = [p for p in plugins if p["skills"] + p["agents"] + p["commands"] and not used(p)] if u["transcripts"] else []
    unused = [p["name"] for p in cand if not p.get("hooks_or_mcp")]
    opaque_pl = [p["name"] for p in cand if p.get("hooks_or_mcp")]
    enough = u["transcripts"] >= MIN_SESSIONS
    mcp_unused = [s for s in mcp if not any(s in t for t in u["tools"])] if u["transcripts"] else []
    sug = []
    for n in unused if enough else ():
        sug.append("plugin %s unused in the last %d days: consider enabledPlugins false in <project>/.claude/settings.json (diagnostic only, not applied)" % (n, days))
    if enough and (us["skills"] > 5 or any(p["disable_model_invocation"] == 0 and p["skills"] > 10 for p in plugins)):
        sug.append("many skills load their descriptions at startup: skillOverrides (user skills) or disable-model-invocation for rarely used ones may reduce it")
    sp, sres = session_for(cwd)
    obs = None
    for p in [sp] if sp else ():
        m = [r for r in thread_rows(p) if not r["side"]]
        if m:
            obs = {"transcript": os.path.basename(p), "tokens": prompt_tokens(m[0]["u"]), "label": "MEASURED"}
    modes_dir = os.path.join(HERE, "modes")
    mode = (A.load_config()[0].get("communication") or {}).get("modes", {}).get("orchestrator", "compact")
    mode = mode if isinstance(mode, str) and re.match(r"^[\w-]+$", mode) else "compact"
    aar_scan = scan_dir(os.path.dirname(HERE))
    path_tools = {t: (is_ast_grep(t) if t in ("ast-grep", "sg") else bool(shutil.which(t))) for t in ("rg", "fd", "fdfind", "ast-grep", "sg", "ctags", "jq", "git")}
    return {
        "cwd": cwd, "claude_md": mds, "memory": memory_state(cwd, sp),
        "session": {k: sres[k] for k in ("sid", "source", "reason")},
        "plugins": [{k: v for k, v in p.items() if k != "_names"} for p in plugins],
        "user_skills": {k: us[k] for k in ("skills", "agents", "commands", "description_chars", "disable_model_invocation")} | {"count": us["skills"]},
        "project_skills": {k: ps[k] for k in ("skills", "agents", "commands", "description_chars", "disable_model_invocation")} | {"count": ps["skills"]},
        "skill_overrides": st["skillOverrides"],
        "mcp": {"servers": mcp, "enable_tool_search": os.environ.get("ENABLE_TOOL_SEARCH")},
        "aar": {"policy_bytes": len(pol.encode("utf-8")), "orchestrator_mode": mode, "mode_bytes": size(os.path.join(modes_dir, mode + ".md")) or 0,
                "description_chars": aar_scan["description_chars"]},
        "observed_startup": obs,
        "pruning": {"days": days, "transcripts": u["transcripts"], "sample_sufficient": enough, "plugins_never_used": unused, "usage_not_observable": opaque_pl, "mcp_never_called": mcp_unused, "suggestions": sug, "label": "diagnostic only; nothing is applied"},
        "duplicates": {"count": len(dup), "files": sorted({f for v in dup.values() for f in v})},
        "tools": path_tools, "lsp_servers_declared": lsp,
        "labels": {"bytes/transcript/counts": "MEASURED", "tokens_est": "ESTIMATE (bytes/4)", "pruning": "DERIVED"}}


def fmt_context(r):
    o = ["AAR startup-context audit for %s (paths, sizes, counts only)" % r["cwd"]]
    for f in r["claude_md"]:
        o.append("CLAUDE.md %s: %d bytes (~%d tokens [ESTIMATE]) imports=%d" % (f["path"], f["bytes"], f["tokens_est"], len(f["imports"])))
    o.append("session: %s (%s)%s" % (r["session"]["sid"] or "UNKNOWN", r["session"]["source"], " " + r["session"]["reason"] if r["session"]["reason"] else ""))
    o.append("auto memory MEMORY.md: %s%s" % (r["memory"]["state"], " (%d bytes)" % r["memory"]["bytes"] if r["memory"]["bytes"] is not None else ""))
    for p in r["plugins"]:
        o.append("plugin %s: skills=%d agents=%d commands=%d description_chars=%d (cap %d/skill) disable-model-invocation=%d%s" % (
            p["name"], p["skills"], p["agents"], p["commands"], p["description_chars"], SKILL_CAP, p["disable_model_invocation"], "" if p["installed"] else " (not installed)"))
    for k in ("user_skills", "project_skills"):
        o.append("%s: %d skills, description_chars=%d, disable-model-invocation=%d" % (k, r[k]["count"], r[k]["description_chars"], r[k]["disable_model_invocation"]))
    if r["skill_overrides"]:
        o.append("skillOverrides: " + json.dumps(r["skill_overrides"]))
    o.append("MCP servers (names only): %s | ENABLE_TOOL_SEARCH=%s" % (", ".join(r["mcp"]["servers"]) or "none", r["mcp"]["enable_tool_search"]))
    a = r["aar"]
    o.append("AAR share: policy.md %d bytes + mode %s %s bytes + plugin descriptions %d chars" % (a["policy_bytes"], a["orchestrator_mode"], a["mode_bytes"], a["description_chars"]))
    ob = r["observed_startup"]
    o.append("observed startup: %s" % ("%d tokens [MEASURED] (first main-thread request of the resolved session transcript)" % ob["tokens"] if ob else "N/A (no transcript)"))
    pr = r["pruning"]
    tag = "[DERIVED]" if pr["sample_sufficient"] else "insufficient sample (%d sessions) [INFERRED]" % pr["transcripts"]
    o.append("usage over %d days (%d transcripts): plugins never used=%s | MCP never called=%s %s" % (pr["days"], pr["transcripts"], pr["plugins_never_used"] or "none", pr["mcp_never_called"] or "none", tag))
    if pr["usage_not_observable"]:
        o.append("  usage not observable from transcripts (hooks/MCP): %s" % ", ".join(pr["usage_not_observable"]))
    o += ["  suggestion (not applied): " + s for s in pr["suggestions"]]
    o.append("duplicate instruction lines (>=40 chars) in 2+ files: %d %s" % (r["duplicates"]["count"], r["duplicates"]["files"] if r["duplicates"]["count"] else ""))
    o.append("tools: " + " ".join("%s=%s" % (k, "yes" if v else "no") for k, v in r["tools"].items()) + " | plugin lspServers declared: %s" % ("yes" if r["lsp_servers_declared"] else "no"))
    return "\n".join(o)


# ---- startup: what the first request carried (names and sizes only, never content) ----
ENTRY = re.compile(r"^\s*-\s+([\w.@/-]+(?::[\w.@/-]+)*)(?::\s|\s|$)")
NOPREFIX = "(no plugin prefix: user/built-in)"


def jlen(v):
    return len(json.dumps(v, ensure_ascii=False, separators=(",", ":")))


def tlen(v):
    return len(v) if isinstance(v, str) else 0


def entry_prefix(entries):
    """chars per plugin prefix from `- name: desc` entries; a line not starting with `- ` continues the previous entry."""
    g, cur = {}, None
    for ln in entries:
        m = ENTRY.match(ln)
        if m:
            n = m.group(1)
            cur = n.split(":")[0] if ":" in n else NOPREFIX
        if cur is not None:
            g[cur] = g.get(cur, 0) + len(ln) + 1
    return g


def merge_sum(a, b):
    for k, v in b.items():
        a[k] = a.get(k, 0) + v


def startup_report(path, cwd=None):
    """Breakdown of the first main-thread request from the transcript entries written before the first assistant message."""
    pre, first = [], None
    for d in M.lines(path):
        if d.get("type") == "assistant" and isinstance((d.get("message") or {}).get("usage"), dict) and not d.get("isSidechain"):
            first = d
            break
        pre.append(d)
    att = {}
    for d in pre:
        a = d.get("attachment")
        if d.get("type") == "attachment" and isinstance(a, dict):
            att.setdefault(str(a.get("type")), []).append(a)
    shape = next((d.get("shape") for d in pre if d.get("type") == "api-request-shape" and isinstance(d.get("shape"), dict)), None)
    comp = {}  # name -> chars; flat, no overlap: the sum is what gets compared with the measured total
    system, src = None, "api-request-shape"
    if shape and isinstance(shape.get("system"), list):
        system = [tlen(b.get("text")) if isinstance(b, dict) else tlen(b) for b in shape["system"]]
    else:
        ps = next((a.get("systemPrompt") for a in att.get("prompt_snapshot", ()) if isinstance(a.get("systemPrompt"), list)), None)
        if ps is not None:
            system, src = [tlen(x) if isinstance(x, str) else jlen(x) for x in ps], "prompt_snapshot"
    comp["system prompt"] = sum(system) if system is not None else None
    tools = []
    if shape and isinstance(shape.get("tools"), list):
        tools = [(str(t.get("name")) if isinstance(t, dict) else "?", jlen(t)) for t in shape["tools"]]
    comp["tool schemas (eager)"] = sum(c for _, c in tools) if tools else None
    skills, agents, mcp_i, deferred, hooks, instr = {}, {}, {}, 0, {}, []
    for a in att.get("skill_listing", ()):
        merge_sum(skills, entry_prefix(str(a.get("content") or "").split("\n")))
    for a in att.get("agent_listing_delta", ()):
        merge_sum(agents, entry_prefix([x for x in a.get("addedLines") or () if isinstance(x, str)]))
    for a in att.get("mcp_instructions_delta", ()):
        for n, b in zip(a.get("addedNames") or (), a.get("addedBlocks") or ()):
            mcp_i[str(n)] = mcp_i.get(str(n), 0) + tlen(b)
    for a in att.get("deferred_tools_delta", ()):
        deferred += sum(len(x) + 1 for x in a.get("addedLines") or () if isinstance(x, str))
    for a in list(att.get("hook_additional_context", [])) + [x for x in att.get("hook_success", []) if x.get("content")]:
        if a.get("hookEvent") != "SessionStart" and a.get("type") != "hook_additional_context":
            continue
        c = a.get("content")
        c = c if isinstance(c, list) else [c]
        kinds = a.get("hookKinds") or []
        for i, x in enumerate(c):
            k = str(kinds[i] if i < len(kinds) else kinds[-1] if kinds else "unknown").replace("PluginHookText", "").strip()
            who = "unidentified hook" if k in ("", "unknown") else k
            if a.get("hookEvent") == "SessionStart":
                hooks[who] = hooks.get(who, 0) + tlen(x)
    for a in att.get("instructions", ()):
        for f in a.get("files") or ():
            if isinstance(f, dict):
                instr.append((str(f.get("path")), tlen(f.get("content"))))
    ctx = sum(jlen(a.get("context")) for a in att.get("session_context", ()))
    prompt = 0
    for d in pre:
        if d.get("type") == "user":
            c = (d.get("message") or {}).get("content")
            prompt += tlen(c) if isinstance(c, str) else sum(tlen(b.get("text")) for b in c if isinstance(b, dict)) if isinstance(c, list) else 0
    comp["skill listing"] = sum(skills.values()) if skills else None
    comp["agent listing"] = sum(agents.values()) if agents else None
    comp["MCP instructions"] = sum(mcp_i.values()) if mcp_i else None
    comp["deferred tool names"] = deferred or None
    comp["SessionStart/other hook context"] = sum(hooks.values()) if hooks else None
    comp["CLAUDE.md instructions"] = sum(c for _, c in instr) if instr else None
    comp["session context"] = ctx or None
    comp["initial user prompt(s)"] = prompt or None
    est = sum(v for v in comp.values() if v) // 4
    measured = prompt_tokens(first["message"]["usage"]) if first else None
    mcp_t = {}
    for n, c in tools:
        if n.startswith("mcp__"):
            srv = n.split("__")[1] if n.count("__") >= 2 else n
            mcp_t[srv] = mcp_t.get(srv, 0) + c
    plugins = {}
    for src_, g in (("skills", skills), ("agents", agents)):
        for k, v in g.items():
            plugins.setdefault(k, {"skills": 0, "agents": 0, "hooks": 0})[src_] += v
    for k, v in hooks.items():
        plugins.setdefault(k.split("@")[0], {"skills": 0, "agents": 0, "hooks": 0})["hooks"] += v
    r = {"transcript": os.path.basename(path), "components": {k: {"chars": v, "tokens_est": None if v is None else v // 4} for k, v in comp.items()},
         "system_blocks": system, "system_source": src if system is not None else "N/A",
         "tools": sorted(tools, key=lambda x: -x[1]), "mcp_tools_by_server": mcp_t, "mcp_instructions_by_server": mcp_i,
         "skills_by_prefix": skills, "agents_by_prefix": agents, "hooks": hooks, "instructions": instr, "deferred_names_chars": deferred,
         "estimated_tokens": est, "measured_tokens": measured,
         "unattributed_tokens": None if measured is None else measured - est,
         "plugins": plugins}
    r["opportunities"] = opportunities(r, cwd)
    return r


def opportunities(r, cwd):
    """Ranked suggestions only (nothing is applied). Each names the native lever, or says UNVERIFIED."""
    enabled = {}
    try:
        enabled = {k: v for k, v in merged_settings(os.path.abspath(cwd or os.getcwd()), A.config_dir())["enabledPlugins"].items()}
    except Exception:
        pass
    o = []
    for name, v in r["plugins"].items():
        c = v["skills"] + v["agents"] + v["hooks"]
        if name == NOPREFIX:
            o.append((c // 4, "user/built-in skills and agents listing", "skillOverrides {\"<skill>\": \"off\"} for user/built-in skills; disable-model-invocation: true in your own SKILL.md"))
            continue
        key = next((k for k in enabled if k.split("@")[0] == name), None)
        what = "plugin %s (skills+agents listing %d chars, hooks %d chars)" % (name, v["skills"] + v["agents"], v["hooks"])
        if key:
            lever = "enabledPlugins {\"%s\": false} in <project>/.claude/settings.json" % key
        elif v["skills"] + v["agents"]:
            lever = "not in enabledPlugins (built-in/account-level source): skillOverrides per skill; removing the whole set is UNVERIFIED"
        else:
            what, lever = "SessionStart hook context from %s" % name, "find the plugin/settings entry that registers this hook and disable it there (owner not resolvable from the transcript)"
        o.append((c // 4, what, lever))
    for srv in set(r["mcp_tools_by_server"]) | set(r["mcp_instructions_by_server"]):
        c = r["mcp_tools_by_server"].get(srv, 0) + r["mcp_instructions_by_server"].get(srv, 0)
        o.append((c // 4, "MCP %s (tool schemas %d chars + instructions %d chars)" % (srv, r["mcp_tools_by_server"].get(srv, 0), r["mcp_instructions_by_server"].get(srv, 0)),
                  "disable the server/claude.ai connector for this project, or ENABLE_TOOL_SEARCH to defer its schemas"))
    bi = [(n, c) for n, c in r["tools"] if not n.startswith("mcp__")]
    if bi:
        o.append((sum(c for _, c in bi) // 4, "built-in tool schemas (%d tools, largest: %s)" % (len(bi), ", ".join("%s=%d" % x for x in bi[:3])),
                  "permissions.deny for unused built-in tools: UNVERIFIED that Claude Code removes the tool from the request"))
    if r["deferred_names_chars"]:
        o.append((r["deferred_names_chars"] // 4, "deferred tool names list", "fewer MCP servers/connectors enabled for this project shrink it"))
    ci = r["components"]["CLAUDE.md instructions"]["chars"]
    if ci:
        o.append((ci // 4, "CLAUDE.md instructions (%d file(s))" % len(r["instructions"]), "no toggle: trim the files, or move rarely needed parts to on-demand files/skills"))
    return [{"tokens_est": t, "what": w, "lever": l, "label": "ESTIMATE"} for t, w, l in sorted(o, key=lambda x: -x[0]) if t > 0]


def fmt_startup(r):
    o = ["first-request breakdown of %s (names and sizes only; chars [MEASURED], tokens = chars/4 [ESTIMATE])" % r["transcript"]]
    for k, v in r["components"].items():
        o.append("  %-34s %s" % (k, "N/A (entry absent)" if v["chars"] is None else "%8d chars  ~%6d tokens" % (v["chars"], v["tokens_est"])))
    o.append("  system prompt source: %s; blocks=%s" % (r["system_source"], r["system_blocks"] if r["system_blocks"] is not None else "N/A"))
    o.append("tools (eager, name: chars of JSON schema), %d:" % len(r["tools"]))
    srv = {}
    for n, c in r["tools"]:
        if n.startswith("mcp__"):
            srv.setdefault(n.split("__")[1] if n.count("__") >= 2 else n, []).append((n, c))
        else:
            o.append("  %s: %d" % (n, c))
    for s_, ts in sorted(srv.items(), key=lambda x: -sum(c for _, c in x[1])):
        o.append("  MCP %s: %d tools, %d chars" % (s_, len(ts), sum(c for _, c in ts)))
        o += ["    %s: %d" % t for t in ts]
    for title, g in (("skill listing", r["skills_by_prefix"]), ("agent listing", r["agents_by_prefix"]), ("MCP instructions", r["mcp_instructions_by_server"]), ("SessionStart hook context", r["hooks"])):
        if g:
            o.append("%s by %s (chars):" % (title, "server" if "MCP" in title else "hook" if "hook" in title else "plugin prefix"))
            o += ["  %s: %d" % kv for kv in sorted(g.items(), key=lambda x: -x[1])]
    for p, c in r["instructions"]:
        o.append("instructions file %s: %d chars" % (p, c))
    m, u = r["measured_tokens"], r["unattributed_tokens"]
    o.append("sum of estimates: %d tokens [ESTIMATE chars/4]" % r["estimated_tokens"])
    o.append("measured total (first assistant usage): %s tokens [MEASURED]" % ("N/A" if m is None else m))
    o.append("unattributed = measured - sum(estimates) = %s tokens [DERIVED]: tokenizer/format difference (chars/4 is not the tokenizer, the wire format adds framing); not distributed over components" % ("N/A" if u is None else u))
    o.append("opportunities, ranked by estimated tokens (suggestions only; nothing is applied):")
    o += ["  ~%d tokens [ESTIMATE] %s -> %s" % (x["tokens_est"], x["what"], x["lever"]) for x in r["opportunities"]] or ["  none"]
    return "\n".join(o)


def find_startup_transcript(cwd, sid=None):
    return session_for(os.path.abspath(cwd), sid)[0]


# ---- cache ----
def ts_secs(t):
    try:
        return datetime.fromisoformat(str(t).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def keeps_cache_on_effort(model):
    m = str(model)
    return "-5-5" in m or bool(re.search(r"fable-(5[.-][1-9]|[6-9])", m))


def thread_rows(path):
    """Deduped (last wins) assistant requests in file order, each with `compact` = a compaction marker came before it."""
    rows, pending = {}, False
    for i, d in enumerate(M.lines(path)):
        if d.get("isCompactSummary") or (d.get("type") == "system" and d.get("subtype") == "compact_boundary"):
            pending = True
            continue
        m = d.get("message") or {}
        if d.get("type") != "assistant" or not isinstance(m.get("usage"), dict):
            continue
        key = m.get("id") or "noid-%d" % i
        prev = rows.get(key)
        eff = [str(d[k]) for k in ("effort", "perTurnEffort") if isinstance(d.get(k), str)]
        rows[key] = {"ts": d.get("timestamp", ""), "model": m.get("model") or "unknown", "u": m["usage"], "effort": eff[0] if eff else None,
                     "compact": (prev["compact"] if prev else False) or pending, "side": bool(d.get("isSidechain"))}
        pending = False
    return list(rows.values())


def split(u):
    cc = u.get("cache_creation") if isinstance(u.get("cache_creation"), dict) else {}
    cw = u.get("cache_creation_input_tokens") or 0
    w5, w1 = cc.get("ephemeral_5m_input_tokens"), cc.get("ephemeral_1h_input_tokens")
    w5, w1 = (cw, 0) if w5 is None and w1 is None else (w5 or 0, w1 or 0)
    return w5, w1


def prompt_tokens(u):
    return sum(u.get(k) or 0 for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))


def analyze_thread(name, rows):
    t = {"thread": name, "requests": len(rows), "cache_read": 0, "cache_write_5m": 0, "cache_write_1h": 0, "thinking_tokens": 0, "efforts": set(), "models": set()}
    den, rebuilds, ttl, gaps = 0, [], 300, 0
    for i, r in enumerate(rows):
        u = r["u"]
        w5, w1 = split(u)
        t["cache_read"] += u.get("cache_read_input_tokens") or 0
        t["cache_write_5m"] += w5
        t["cache_write_1h"] += w1
        den += prompt_tokens(u)
        td = u.get("output_tokens_details")
        t["thinking_tokens"] += (td.get("thinking_tokens") or 0) if isinstance(td, dict) else 0
        t["models"].add(r["model"])
        if r["effort"]:
            t["efforts"].add(r["effort"])
        if i:
            p = rows[i - 1]
            a, b = ts_secs(r["ts"]), ts_secs(p["ts"])
            gap = a - b if a is not None and b is not None else None
            if gap is not None and gap > ttl:
                gaps += 1
            pw5, pw1 = split(p["u"])
            prefix = (p["u"].get("cache_read_input_tokens") or 0) + pw5 + pw1  # growth writes keep cache_read ~ prefix: not a rebuild
            if (w5 + w1) >= 2000 and (u.get("cache_read_input_tokens") or 0) < 0.5 * prefix:
                if r["compact"]:
                    cause = "compaction"
                elif r["model"] != p["model"]:
                    cause = "model change"
                elif gap is not None and gap > ttl:
                    cause = "idle gap > TTL"
                elif r["effort"] and p["effort"] and r["effort"] != p["effort"] and not keeps_cache_on_effort(r["model"]):
                    cause = "effort change"
                else:
                    cause = UNKNOWN
                rebuilds.append({"thread": name, "request": i + 1, "cache_write_tokens": w5 + w1, "cause": cause, "label": "INFERRED"})
        pw5, pw1 = split(u)
        ttl = 3600 if pw1 > 0 else 300 if pw5 > 0 else ttl  # TTL bucket of this request governs the next gap
    t["hit_ratio"] = round(t["cache_read"] / den, 4) if den else None
    t["cache_write"] = t["cache_write_5m"] + t["cache_write_1h"]
    t["efforts"], t["models"] = sorted(t["efforts"]), sorted(t["models"])
    return t, rebuilds, gaps


def find_session(sid=None):
    p, r = session_for(os.getcwd(), sid)
    print("session=%s source=%s%s" % (r["sid"] or "UNKNOWN", r["source"], " " + r["reason"] if r["reason"] else ""), file=sys.stderr)
    return p


def cache_report(sid=None):
    path = find_session(sid)
    if not path:
        return None
    sid = os.path.basename(path)[:-6]
    threads, rebuilds, cold, reuse = [], [], [], 0
    t, rb, _ = analyze_thread("main", thread_rows(path))
    threads.append(t)
    rebuilds += rb
    for ap in sorted(glob.glob(path[:-6] + "/subagents/agent-*.jsonl")):
        rows = thread_rows(ap)
        if not rows:
            continue
        name = os.path.basename(ap)[:-6]
        t, rb, g = analyze_thread(name, rows)
        threads.append(t)
        rebuilds += rb
        reuse += g
        if t["cache_write"] > 0 and t["cache_read"] == 0:
            cold.append(name[6:])
    causes = {r["cause"] for r in rebuilds}
    rec = []
    if reuse:
        rec.append("%d subagent request(s) came after more than 5 min idle; if you reuse agents with SendMessage, subagentPromptCacheTtl \"1h\" (or agent experimental.cacheTtl) may avoid re-writes. Caveat: on API pricing 1h writes cost more per token, and the effect on subscription usage is not observable." % reuse)
    if "model change" in causes:
        rec.append("Mid-session model switches invalidated the cache; if possible choose the model before building a long context.")
    if "idle gap > TTL" in causes:
        rec.append("Long idle gaps expired the cache; if you will continue, /compact before resuming may be cheaper than re-writing the full context.")
    if cold:
        rec.append("%d subagent(s) wrote cache that was never read (cold-start cost); if their tasks are tiny, doing them inline may be cheaper." % len(cold))
    return {"session": sid, "threads": threads, "rebuilds": rebuilds, "subagents": {"cold_start": cold, "reuse_after_expiry": reuse},
            "recommendations": rec,
            "labels": {"threads": "MEASURED", "hit_ratio": "DERIVED", "rebuild.cause": "INFERRED", "recommendations": "INFERRED/hedged; no setting is changed"}}


def fmt_cache(r):
    o = ["session %s" % r["session"]]
    for t in r["threads"]:
        o.append("  %s: requests=%d cache_read=%d write_5m=%d write_1h=%d hit_ratio=%s [DERIVED] thinking=%d efforts=%s models=%s" % (
            t["thread"], t["requests"], t["cache_read"], t["cache_write_5m"], t["cache_write_1h"], t["hit_ratio"], t["thinking_tokens"], ",".join(t["efforts"]) or "N/A", ",".join(t["models"])))
    o.append("rebuilds: %d" % len(r["rebuilds"]))
    for b in r["rebuilds"]:
        o.append("  %s request #%d wrote %d tokens; cause [INFERRED]: %s" % (b["thread"], b["request"], b["cache_write_tokens"], b["cause"]))
    s = r["subagents"]
    o.append("subagents: cold-start (written, never read)=%s; reuse after TTL expiry=%d [INFERRED]" % (s["cold_start"] or "none", s["reuse_after_expiry"]))
    o += ["recommendation: " + x for x in r["recommendations"]]
    return "\n".join(o)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="aar doctor")
    sp = ap.add_subparsers(dest="what", required=True)
    c = sp.add_parser("context")
    c.add_argument("--json", action="store_true")
    c.add_argument("--cwd", default=os.getcwd())
    c.add_argument("--days", type=int, default=14)
    c.add_argument("--startup", action="store_true", help="breakdown of the first request of a session")
    c.add_argument("--session")
    k = sp.add_parser("cache")
    g = k.add_mutually_exclusive_group()
    g.add_argument("--session")
    g.add_argument("--last-session", action="store_true")
    k.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    if a.what == "context" and a.startup:
        p = find_startup_transcript(a.cwd, a.session)
        if not p:
            print("no transcript found", file=sys.stderr)
            return 1
        r = startup_report(p, a.cwd)
        print(json.dumps(r, indent=1) if a.json else fmt_startup(r))
        return 0
    if a.what == "context":
        r = context_report(a.cwd, max(1, a.days))
        print(json.dumps(r, indent=1) if a.json else fmt_context(r))
        return 0
    r = cache_report(a.session)
    if r is None:
        print("no sessions", file=sys.stderr)
        return 1
    print(json.dumps(r, indent=1) if a.json else fmt_cache(r))
    return 0


if __name__ == "__main__":
    sys.exit(main())
