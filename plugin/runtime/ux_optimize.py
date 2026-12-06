"""aar ux optimize scan|preview|apply and aar ux restore list: the backend of /aar:optimize. JSON out. Stdlib only.

Mutation is two-step: `preview` writes a plan (profiles v1 plan + extra fields) under AAR_HOME/ux/plans/<token>.json where
token = sha256(exact file bytes)[:16]; `apply` needs that token and refuses a changed, stale or foreign plan. Only ids (c1...) from
the scan are accepted; component names and descriptions are data. Only <project root>/.claude/settings.local.json is written
(through profiles.apply_plan, which also keeps the backup/manifest used by `aar ctx restore`)."""
import argparse
import contextlib
import hashlib
import io
import json
import os
import re
import sys
import time

import aarlib as A
import doctor as D
import profiles as P
import ux

ux._s("o.insufficient", "Only {n} sessions observed (minimum {m}): 'unused' is not reliable yet.", "Solo {n} sesiones observadas (mínimo {m}): 'sin uso' todavía no es confiable.")
ux._s("o.lost.disable", "Plugin {n}: its skills/agents/commands are not loaded (hooks/MCP of the plugin stop too)", "Plugin {n}: se dejan de cargar sus skills/agentes/comandos (también sus hooks/MCP)")
ux._s("o.lost.name-only", "Skill {n} (name-only): its description leaves the context; it can still be invoked by name", "Skill {n} (name-only): su descripción deja el contexto; sigue invocable por nombre")
ux._s("o.lost.user-invocable-only", "Skill {n} (user-invocable-only): the model can no longer invoke it; you still can with /{n}", "Skill {n} (user-invocable-only): el modelo ya no puede invocarla; vos sí con /{n}")
ux._s("o.lost.off", "Skill {n} (off): disabled entirely, not invocable by the model or by you", "Skill {n} (off): desactivada por completo, no invocable por el modelo ni por vos")
ux._s("o.worktree", "Applies to the main checkout's settings.local.json ({t}), so it affects all worktrees.", "Se aplica al settings.local.json del checkout principal ({t}), por lo que afecta a todos los worktrees.")
ux._s("o.lost.connectors", "All claude.ai connectors of this project", "Todos los conectores de claude.ai de este proyecto")
ux._s("o.restore_note", "Restore is whole-file: settings.local.json goes back to its bytes before the apply.", "La restauración es del archivo completo: settings.local.json vuelve a sus bytes previos al apply.")

TYPES = ("plugin", "skill", "agent", "mcp", "connector")
SCOPE = "project-local settings.local.json"
ID_RE = re.compile(r"(c[1-9][0-9]*)(?::([a-z-]+))?")
TOKEN_RE = re.compile(r"[0-9a-f]{16}")
RID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
MAX_AGE = 3600
PRUNE_AGE = 86400


def bar(frac, width=20):
    n = max(0, min(width, round(frac * width)))
    return "[" + "#" * n + "." * (width - n) + "]"


def _canon(o):
    return (json.dumps(o, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n").encode("utf-8")


def _text(*paths):
    out = []
    for p in paths:
        b = P.rbytes(p)
        if b:
            out.append(b.decode("utf-8", "replace").lower())
    return "\n".join(out)


def _mentioned(name, text):
    base = name.split("@")[0].split(":")[-1].lower()
    return len(base) >= 3 and any(re.search(r"(?<![\w-])" + re.escape(v) + r"(?![\w-])", text) for v in (base, base.replace("-", " ")))


def _desc(path):
    return " ".join(str(D.parse_frontmatter(D.read(path) or "").get("description", "")).split())[:80]


def _worktree(cwd):
    root, top = P.project_root(cwd), P._git(cwd, "rev-parse", "--show-toplevel")
    wt = bool(top) and os.path.realpath(top) != os.path.realpath(root)
    return {"cwd": os.path.abspath(cwd), "root": root, "worktree": wt, "main_checkout": root if wt else None}


def _scan(cwd, days):
    inv = P.inventory(cwd, days)
    cfg = A.load_config()[0]
    enough = inv["transcripts"] >= D.MIN_SESSIONS
    root = P.project_root(cwd)
    text = _text(os.path.join(root, "CLAUDE.md"), os.path.join(cwd, "CLAUDE.md"), os.path.join(A.config_dir(), "CLAUDE.md"))
    extra = {str(x).lower() for x in ((cfg.get("ux") or {}).get("protect") or []) if isinstance(x, str)}
    comps = []

    def listed(x):  # ux.protect: full name (name@market) or bare name, any case
        return x.lower() in extra or x.split("@")[0].split(":")[-1].lower() in extra

    def add(name, typ, source, function, uses, tokens, actions, protect, risk, scope=SCOPE, deps=()):
        if protect:
            cls, why = "PROTECTED", protect
        elif uses:
            cls, why = "IN_USE", f"used {uses}x in the last {days} days"
        elif actions == ["inspect"] or not tokens and typ != "connector":
            cls, why = "UNKNOWN", "no verified lever or no measurable cost: inspect only"
        elif enough:
            cls, why = "RECOMMENDED", f"no use in {inv['transcripts']} sessions"
        else:
            cls, why = "CANDIDATE", f"no use seen, but only {inv['transcripts']} sessions"
        comps.append({"name": name, "type": typ, "source": source, "function": function, "uses": uses, "tokens_est": tokens, "deps": list(deps),
                      "class": cls, "reason": why, "risk": risk, "scope": "inspect-only" if cls == "UNKNOWN" or actions == ["inspect"] else scope,
                      "actions": actions, "preselected": cls == "RECOMMENDED", "label": "ESTIMATE"})

    for p in inv["plugins"]:
        n = p["name"]
        deps = [s["name"] for s in inv["skills"] + inv["agents"] if s.get("plugin") == n]
        prot = ("security plugin" if "security" in n.lower() else "aar itself" if n.split("@")[0] == "aar" else "not installed" if not p["installed"]
                else "hooks/MCP: usage not observable" if p["opaque"] else "named in CLAUDE.md or ux.protect"
                if any(_mentioned(x, text) or listed(x) for x in [n] + deps) else None)
        add(n, "plugin", "plugin", ", ".join(deps)[:80], p["uses"], p["tokens_est"], ["disable"] if p["items"] and p["tokens_est"] else ["inspect"], prot, "low: re-enable with restore", deps=deps)
    ov = P.merged(cwd).get("skillOverrides")
    ov = ov if isinstance(ov, dict) else {}
    for s in inv["skills"]:
        if s["source"] not in ("user", "project") or s["kind"] != "skill" or ov.get(s["name"]) not in (None, "on"):
            continue
        n = s["name"]
        base = A.config_dir() if s["source"] == "user" else os.path.join(cwd, ".claude")  # same dir the inventory scans
        prot = "security skill" if "security" in n.lower() else "aar itself" if n.startswith("aar") else "named in CLAUDE.md or ux.protect" if _mentioned(n, text) or listed(n) else None
        add(n, "skill", s["source"], _desc(os.path.join(base, "skills", n, "SKILL.md")), s["uses"], s["tokens_est"], list(P.SKILL_MODES[1:]), prot, "low: depends on the chosen action")
    inst = (D.jload(os.path.join(A.config_dir(), "plugins", "installed_plugins.json")) or {}).get("plugins") or {}
    for a in inv["agents"]:
        ip = P._install_path(inst, a["plugin"]) if a["source"] == "plugin" else A.config_dir() if a["source"] == "user" else os.path.join(cwd, ".claude")
        fm = D.parse_frontmatter(D.read(os.path.join(ip, "agents", a["name"] + ".md")) or "") if ip else {}
        add(a["name"], "agent", a["source"], " ".join(str(fm.get("description", "")).split())[:80], a["uses"], a["tokens_est"], ["inspect"], None, "n/a")
        comps[-1].update({"model": fm.get("model"), "effort": fm.get("effort")})
    for m in inv["mcp_servers"]:
        add(m["name"], "mcp", "mcp", "", m["uses"], None, ["inspect"], None, "n/a", "inspect-only")
    cons = inv["claude_ai_connectors"]
    if cons and not inv["connectors_disabled"]:
        add("claude.ai connectors", "connector", "claude.ai", ", ".join(c["name"] for c in cons)[:80], sum(c["uses"] for c in cons), None, ["disable-all"], None,
            "medium: disables every claude.ai connector for this project")
    comps = [dict({"id": f"c{i}"}, **c) for i, c in enumerate(comps, 1)]
    sha = hashlib.sha256(_canon([[c["id"], c["name"], c["type"], c["class"], c["actions"]] for c in comps])).hexdigest()[:16]
    return inv, comps, sha, enough


def removed_tokens(selected):
    """Description tokens freed by the selected components; a skill that is one of a selected plugin's own items is not counted twice."""
    covered = {d for c in selected if c["type"] == "plugin" for d in c["deps"]}
    return sum(c.get("tokens_est") or 0 for c in selected if c["type"] in ("plugin", "skill") and not (c["type"] == "skill" and c["name"] in covered))


def _fail(msg, rc=2):
    print(json.dumps({"error": msg}, ensure_ascii=False))
    return rc


def scan(cwd, days, typ, lg):
    inv, comps, sha, enough = _scan(cwd, days)
    out = [c for c in comps if not typ or c["type"] == typ]
    return {"project": _worktree(cwd), "sessions": inv["transcripts"], "min_sessions": D.MIN_SESSIONS, "enough": enough, "days": days,
            "totals": {"description_tokens_est": P.counts(inv)["description_tokens_est"], "label": "ESTIMATE"}, "scan_sha": sha, "components": out,
            "note": ux.T("o.insufficient", lg).format(n=inv["transcripts"], m=D.MIN_SESSIONS) if not enough else ""}


def plans_dir():
    return os.path.join(A.aar_home(), "ux", "plans")


def preview(cwd, days, sels, scan_sha, lg):
    cwd = os.path.abspath(cwd)
    inv, comps, sha, enough = _scan(cwd, days)
    if not scan_sha or scan_sha != sha:
        return _fail("--scan-sha is required and must match the scan that was shown: run scan again")
    chosen = {}
    for raw in sels:
        m = ID_RE.fullmatch(raw)
        c = m and next((x for x in comps if x["id"] == m.group(1)), None)
        if not c:
            return _fail(f"unknown selection {raw!r}: use ids from the scan (c1, c2...)")
        act = m.group(2) or c["actions"][0]
        if c["class"] not in ("RECOMMENDED", "CANDIDATE") or act not in c["actions"] or act == "inspect":
            return _fail(f"{m.group(1)} ({c['name']}) cannot be changed: class {c['class']}, actions {c['actions']}")
        chosen[c["id"]] = (c, act)
    if not chosen:
        return _fail("empty selection")
    names = [c["name"] for c, _ in chosen.values()]
    plan = P.make_plan(cwd, days, allow=names)  # no keep list: its base-name matching would also hit a plugin and a skill sharing a name; changes are picked by exact key below
    keep, sel = [], []
    for cid, (c, act) in chosen.items():
        key = "disableClaudeAiConnectors" if c["type"] == "connector" else {"plugin": "enabledPlugins.", "skill": "skillOverrides."}[c["type"]] + c["name"]
        ch = next((x for x in plan["changes"] if x["key"] == key), None)
        if not ch:
            return _fail(f"{cid} ({c['name']}) is not proposable by the profile engine")
        if c["type"] == "skill":
            ch["value"] = act
        if str(ch.get("risk", "")).startswith("high:"):
            ch["risk"] = "medium: insufficient sample, selected by the user"
        keep.append(ch)
        sel.append({"id": cid, "name": c["name"], "action": act})
    plan["changes"] = keep
    before, removed = P.counts(inv)["description_tokens_est"], removed_tokens([c for c, _ in chosen.values()])
    plan.update({"origin": "ux-manual", "selection": sel, "scan_sha": sha, "created_ts": time.time(), "estimate_tokens_saved": removed})
    try:
        P.check_plan(plan)
    except P.PlanError as e:
        return _fail(str(e))
    b = _canon(plan)
    token = hashlib.sha256(b).hexdigest()[:16]
    path = os.path.join(plans_dir(), token + ".json")
    os.makedirs(plans_dir(), mode=0o700, exist_ok=True)
    for f in os.listdir(plans_dir()):  # unapplied plans older than a day
        fp = os.path.join(plans_dir(), f)
        try:
            if f.endswith(".json") and time.time() - os.stat(fp).st_mtime > PRUNE_AGE:
                os.remove(fp)
        except OSError:
            pass
    P.wbytes(path, b, 0o600)
    lost = [ux.T("o.lost.connectors", lg) if c["type"] == "connector" else ux.T("o.lost.disable", lg).format(n=c["name"]) if c["type"] == "plugin"
            else ux.T("o.lost." + a, lg).format(n=c["name"]) for c, a in chosen.values()]
    wt = _worktree(cwd)
    warns = [ux.T("o.insufficient", lg).format(n=inv["transcripts"], m=D.MIN_SESSIONS)] if not enough else []
    ign = P.not_ignored_warning(cwd)
    if ign:
        warns.append(ign)
    if wt["worktree"]:
        warns.append(ux.T("o.worktree", lg).format(t=plan["target"]))
    est = {"before": before, "removed": removed, "after": before - removed, "pct": round(100 * removed / before, 2) if before else 0.0,
           "label": "ESTIMATE description tokens (chars/4)"}
    return {"token": token, "plan_path": path, "changes": [{"key": c["key"], "value": c["value"]} for c in keep], "estimate": est,
            "bar": bar(removed / before if before else 0), "affected": names, "capabilities_lost": lost, "scope": SCOPE, "restart_required": True,
            "target": plan["target"], "main_checkout": wt["main_checkout"], "warnings": warns}


def _strict(plan):
    """Error text unless every change is exactly one the optimizer can build from a selection entry (and vice versa)."""
    sel = plan.get("selection")
    if not isinstance(sel, list) or not sel or not all(isinstance(x, dict) and isinstance(x.get("name"), str) and isinstance(x.get("action"), str) for x in sel):
        return "plan has no valid selection"
    want = []
    for x in sel:
        n, a = x["name"], x["action"]
        want.append(("disableClaudeAiConnectors", True) if (n, a) == ("claude.ai connectors", "disable-all") else (f"enabledPlugins.{n}", False) if a == "disable"
                    else (f"skillOverrides.{n}", a) if a in P.SKILL_MODES[1:] else None)
    got = []
    for c in plan["changes"]:
        k, v, p = c.get("key"), c.get("value"), c.get("path")
        ok = (k, v) in (("disableClaudeAiConnectors", True),) and p == [k] or isinstance(k, str) and (
            (k.startswith("enabledPlugins.") and v is False and p == ["enabledPlugins", k[15:]]) or
            (k.startswith("skillOverrides.") and v in P.SKILL_MODES and p == ["skillOverrides", k[15:]]))
        if not ok:
            return f"change {k!r} is not one the optimizer produces"
        got.append((k, v))
    return None if None not in want and sorted(map(repr, want)) == sorted(map(repr, got)) else "changes do not match the selection"


def apply(cwd, token):
    cwd = os.path.abspath(cwd)
    if not TOKEN_RE.fullmatch(token or ""):
        return _fail("invalid token")
    path = os.path.join(plans_dir(), token + ".json")
    b = P.rbytes(path)
    if b is None:
        return _fail("no plan for this token (already applied, expired or never previewed)")
    if hashlib.sha256(b).hexdigest()[:16] != token:
        return _fail("plan file does not match its token: modified after preview, nothing written")
    try:
        plan = json.loads(b.decode("utf-8"))
        P.check_plan(plan)
    except (ValueError, P.PlanError) as e:
        return _fail(f"invalid plan: {e}")
    bad = _strict(plan)
    if bad:
        return _fail("invalid plan: " + bad)
    ts = plan.get("created_ts")
    if isinstance(ts, bool) or not isinstance(ts, (int, float)):
        return _fail("invalid plan: bad creation time")
    age = time.time() - ts
    if plan.get("origin") != "ux-manual" or not -60 <= age <= MAX_AGE:
        return _fail("plan is stale or not from the optimizer preview: run preview again")
    _, comps, _, _ = _scan(cwd, plan.get("days") if isinstance(plan.get("days"), int) and not isinstance(plan.get("days"), bool) else 14)
    kinds = {"disable": "plugin", "disable-all": "connector"}
    for x in plan["selection"]:  # defense in depth: the component must still be changeable now
        if not any(c["name"] == x["name"] and c["type"] == kinds.get(x["action"], "skill") and c["class"] in ("RECOMMENDED", "CANDIDATE") for c in comps):
            return _fail(f"{x['name']} is no longer a changeable component: run preview again")
    if plan.get("cwd") != cwd or plan.get("target") != P.local_path(cwd):
        return _fail(f"plan was made for {plan.get('cwd')}, not for this project")
    if P.sha(P.rbytes(P.local_path(cwd))) != plan.get("before_sha"):
        return _fail("settings.local.json changed since the preview: run preview again")
    out, e = io.StringIO(), io.StringIO()
    with contextlib.redirect_stderr(e):
        rc = P.apply_plan(plan, cwd, True, out)
    m = re.search(r"--id (\S+)", out.getvalue())
    if rc or not m:
        return _fail((e.getvalue().strip() or "nothing applied").replace("ERROR ", ""), rc or 2)
    st, ok = P.merged(cwd), True
    for c in plan["changes"]:
        v = st
        for k in c["path"]:
            v = v.get(k) if isinstance(v, dict) else None
        ok = ok and v == c["value"]
    warns = [ln[8:] if ln.startswith("WARNING ") else ln for ln in e.getvalue().splitlines() if ln.strip()]
    try:
        os.remove(path)
    except OSError as x:  # the apply already succeeded: report it, do not fail
        warns.append(f"applied, but the plan file {path} could not be removed: {x}")
    print(json.dumps({"applied": True, "warnings": warns, "restore_id": m.group(1), "verified": ok, "restart_required": True, "restore_cmd": f"aar ctx restore --id {m.group(1)}"}))
    return 0


def restore_list(cwd, lg):
    cwd, rows, warns = os.path.abspath(cwd), [], []
    cur = P.sha(P.rbytes(P.local_path(cwd)))
    for m in reversed(P.manifests(cwd)):
        try:
            rid = m["id"]
            if not isinstance(rid, str) or not RID_RE.fullmatch(rid) or not isinstance(m["existed"], bool) or not isinstance(m["after_sha"], str) or not isinstance(m["before_sha"], str):
                raise ValueError("bad fields")
            plan = m.get("plan")
            if plan is not None and not (isinstance(plan, dict) and isinstance(plan.get("changes", []), list)):
                raise ValueError("bad plan")
            plan = plan or {}
            bak = P.rbytes(os.path.join(P.pdir(cwd), rid, "settings.local.json.bak"))
            state = "restored" if m.get("restored") else "clean" if cur in (m["after_sha"], m["before_sha"]) else "modified-since"
            rows.append({"id": rid, "date": re.sub(r"^(\d{4})(\d\d)(\d\d)T(\d\d)(\d\d)(\d\d).*", r"\1-\2-\3T\4:\5:\6", rid),
                         "changes": [[c["key"], c["value"]] for c in plan.get("changes", [])], "est_tokens": plan.get("estimate_tokens_saved", 0),
                         "backup_present": (not m["existed"]) or (bak is not None and P.sha(bak) == m["before_sha"]), "restored": bool(m.get("restored")), "state": state,
                         "restore_cmd": f"aar ctx restore --id {rid}" + (" --force" if state == "modified-since" else "")})
        except (KeyError, TypeError, ValueError, AttributeError) as e:
            warns.append(f"skipped unreadable manifest {m.get('id') if isinstance(m, dict) else '?'!r}: {e}")
    return {"project": _worktree(cwd), "restores": rows, "warnings": warns, "note": ux.T("o.restore_note", lg)}


def main(argv):
    ap = argparse.ArgumentParser(prog="aar ux")
    ap.add_argument("group", choices=["optimize", "restore"])
    ap.add_argument("sub", choices=["scan", "preview", "apply", "list"])
    ap.add_argument("--project", default=os.getcwd())
    ap.add_argument("--days", type=int, default=14)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--lang", choices=["en", "es"])
    ap.add_argument("--type", choices=TYPES)
    ap.add_argument("--select", nargs="+", default=[])
    ap.add_argument("--scan-sha")
    ap.add_argument("--token")
    a = ap.parse_args(argv)
    lg, cwd = ux.lang(a.lang), os.path.abspath(a.project)
    if (a.group, a.sub) not in (("optimize", "scan"), ("optimize", "preview"), ("optimize", "apply"), ("restore", "list")):
        return _fail(f"unknown command: {a.group} {a.sub}")
    try:
        if a.sub == "apply":
            return apply(cwd, a.token)
        res = scan(cwd, a.days, a.type, lg) if a.sub == "scan" else restore_list(cwd, lg) if a.sub == "list" else preview(cwd, a.days, a.select, a.scan_sha, lg)
    except (OSError, ValueError) as e:
        return _fail(str(e), 1)
    if isinstance(res, int):
        return res
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0
