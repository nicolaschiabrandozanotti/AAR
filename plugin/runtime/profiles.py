#!/usr/bin/env python3
"""Active, reversible context/cache/model profiles per project. Stdlib only, no network, no model calls.

aar ctx inventory|plan|apply|validate|restore, aar profile apply NAME, aar launch NAME.
Only <project-root>/.claude/settings.local.json is ever written (never ~/.claude/settings.json nor the project's
.claude/settings.json). Since Claude Code 2.1.211 that file lives at the git repository root (in a git worktree: at the MAIN
checkout's root), not in the starting dir; project_root() resolves it, outside git it is the cwd. Backups + manifests live under AAR_HOME/profiles/<project-hash>/<id>/.
The main session model cannot be changed by a plugin: `model`/`effortLevel` here are project settings that
Claude Code reads at startup, and `aar launch` prints the equivalent `claude --model .. --effort ..` command."""
import argparse, difflib, errno, hashlib, json, os, re, shlex, stat, subprocess, sys, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import aarlib as A
import doctor as D

TTLS = ("5m", "1h")
EFFORTS = ("low", "medium", "high", "xhigh")
SKILL_MODES = ("on", "name-only", "user-invocable-only", "off")
LOCK_TIMEOUT = 5
CUR = object()  # "read the real settings.local.json"
ENV_TS = re.compile(r"^(true|auto|false|auto:\d+)$")
CLI_VAL = re.compile(r"^[A-Za-z0-9._:\[\]][A-Za-z0-9._:\[\]-]*$")  # launch --exec: no leading '-', no other characters


# ---- files ----
def sha(b):
    return "absent" if b is None else hashlib.sha256(b).hexdigest()


def rbytes(p):
    try:
        with open(p, "rb") as f:
            return f.read()
    except FileNotFoundError:
        return None


def wbytes(p, b, mode=None):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = f"{p}.{os.getpid()}.tmp"
    with open(tmp, "wb") as f:
        f.write(b)
    if mode is not None:
        os.chmod(tmp, mode)
    os.replace(tmp, p)


def fmode(p):
    try:
        return stat.S_IMODE(os.stat(p).st_mode)
    except OSError:
        return None


class PlanError(ValueError):
    pass


def _git(cwd, *args):
    try:
        r = subprocess.run(["git", "-C", cwd, *args], capture_output=True, text=True, timeout=10, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def project_root(cwd):
    """Where Claude Code reads settings.local.json: the git toplevel, or the main checkout's root inside a worktree; cwd outside git."""
    cwd = os.path.abspath(cwd)
    top = _git(cwd, "rev-parse", "--show-toplevel") if os.path.isdir(cwd) else None
    if not top:
        return cwd
    common = _git(cwd, "rev-parse", "--path-format=absolute", "--git-common-dir")
    return os.path.dirname(common) if common and os.path.basename(common) == ".git" else top


def unsafe_project(cwd):
    """Reason string when the settings target of `cwd` must not be written (missing dir, $HOME, inside the Claude config dir,
    or resolving outside the project root through a symlink), else None."""
    root = project_root(cwd)
    real = os.path.realpath(root)
    if not os.path.isdir(real):
        return f"project dir does not exist: {cwd}"
    tgt = os.path.realpath(local_path(cwd))
    if tgt != os.path.join(real, ".claude", "settings.local.json"):
        return f"refusing to use {local_path(cwd)}: it resolves to {tgt}, outside the project root {real} (symlink)"
    if real == os.path.realpath(os.path.expanduser("~")):
        return "refusing to write project settings in $HOME (they would act as user-level settings)"
    cfg = os.path.realpath(A.config_dir())
    if os.path.commonpath([real, cfg]) == cfg:
        return f"project is inside the Claude config dir ({cfg})"
    return None


def lock(cwd):
    os.makedirs(pdir(cwd), mode=0o700, exist_ok=True)
    return A.FileLock(os.path.join(pdir(cwd), ".lock"), timeout=LOCK_TIMEOUT).acquire()


def local_path(cwd):
    return os.path.join(project_root(cwd), ".claude", "settings.local.json")


def pdir(cwd):
    return os.path.join(A.aar_home(), "profiles", hashlib.sha256(project_root(cwd).encode()).hexdigest()[:12])


def not_ignored_warning(cwd):
    """Warning text when git does not ignore the settings target (it could be committed), else None. .gitignore is never edited."""
    root, t = project_root(cwd), local_path(cwd)
    if _git(root, "rev-parse", "--show-toplevel") is None:
        return None
    r = subprocess.run(["git", "-C", root, "check-ignore", "-q", "--", t], capture_output=True, stdin=subprocess.DEVNULL)
    return f"{t} is not covered by .gitignore/excludes in this git repo and may be committed; add it to .gitignore or .git/info/exclude" if r.returncode == 1 else None


def parse_obj(b):
    """dict from settings bytes (absent -> {}); ValueError when not valid JSON or not an object."""
    if b is None:
        return {}
    try:
        d = json.loads(b.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as e:
        raise ValueError(f"settings.local.json is not valid JSON ({e})")
    if not isinstance(d, dict):
        raise ValueError("settings.local.json root is not a JSON object")
    return d


# ---- effective settings (read-only: user + project + local) ----
def merged(cwd, local=CUR):
    out = {}
    cfg = A.config_dir()
    root = project_root(cwd)  # the starting dir's file is still read, the root's wins on conflicts
    paths = [os.path.join(cfg, "settings.json")] + [os.path.join(d, ".claude", "settings.json") for d in dict.fromkeys((cwd, root))] + [None]
    for p in paths:
        if p is None:
            b = rbytes(local_path(cwd)) if local is CUR else local
            try:
                d = parse_obj(b)
            except ValueError:
                d = {}
        else:
            d = D.jload(p)
        if not isinstance(d, dict):
            continue
        for k, v in d.items():
            out[k] = {**out[k], **v} if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def items_of(root):
    """[(kind, name, chars)] of skills/agents/commands under a plugin root or .claude dir (doctor's description rules)."""
    out = []
    for kind, pat, sub in (("skill", "skills", None), ("agent", "agents", ".md"), ("command", "commands", ".md")):
        base = os.path.join(root, pat)
        for n in sorted(_ls(base)):
            if kind == "skill":
                p = os.path.join(base, n, "SKILL.md")
                if os.path.isfile(p):
                    out.append((kind, n, D.desc_chars(p)[0]))
            elif n.endswith(sub):
                out.append((kind, n[:-3], len(D.parse_frontmatter(D.read(os.path.join(base, n)) or "").get("description", ""))))
    return out


def _ls(p):
    try:
        return os.listdir(p)
    except OSError:
        return []


def _install_path(inst, name):
    ent = inst.get(name)
    ent = ent[-1] if isinstance(ent, list) and ent else ent
    ip = ent.get("installPath") if isinstance(ent, dict) else None
    return ip if ip and os.path.isdir(ip) else None


def connectors(cwd, u):
    """claude.ai connector names: ever-connected list in .claude.json + tool prefixes seen in transcripts."""
    cfg = A.config_dir()
    d = D.jload(os.path.join(cfg, ".claude.json") if os.environ.get("CLAUDE_CONFIG_DIR") else os.path.join(os.path.expanduser("~"), ".claude.json"))
    names = {}
    for n in (d.get("claudeAiMcpEverConnected") if isinstance(d, dict) and isinstance(d.get("claudeAiMcpEverConnected"), list) else []):
        n = str(n)
        names[n] = "mcp__claude_ai_" + re.sub(r"[^A-Za-z0-9_-]", "_", n.replace("claude.ai ", "", 1)) + "__"
    for t in u["tools"]:
        m = re.match(r"(mcp__claude_ai_[^_].*?__)", t)
        if m and m.group(1) not in names.values():
            names[m.group(1)] = m.group(1)
    return names


def tool_uses(u, prefix):
    return sum(c for t, c in u["tools"].items() if t.startswith(prefix))


# ---- inventory ----
def inventory(cwd, days=14, local=CUR):
    cwd, cfg = os.path.abspath(cwd), A.config_dir()
    st = merged(cwd, local)
    u = D.usage(cwd, cfg, days)
    used = set(u["skills"]) | set(u["agents"]) | set(u["commands"])
    inst = (D.jload(os.path.join(cfg, "plugins", "installed_plugins.json")) or {}).get("plugins") or {}
    ov = st.get("skillOverrides") if isinstance(st.get("skillOverrides"), dict) else {}
    plugins, skills, agents = [], [], []
    for name, on in sorted((st.get("enabledPlugins") or {}).items()):
        if on is not True:
            continue
        ip = _install_path(inst, name)
        its = items_of(ip) if ip else []
        base = name.split("@")[0]
        names = {n for _, n, _ in its}
        uses = sum(1 for x in used if x.split(":")[0] == base or x.split(":")[-1] in names)
        chars = sum(c for _, _, c in its)
        opaque = bool(ip and (D.has_hooks(ip) or os.path.isfile(os.path.join(ip, ".mcp.json"))))
        plugins.append({"name": name, "installed": bool(ip), "opaque": opaque, "items": len(its), "chars": chars, "tokens_est": chars // 4, "uses": uses})
        for k, n, c in its:
            (skills if k != "agent" else agents).append({"name": n, "kind": k, "source": "plugin", "plugin": name, "chars": c,
                                                          "uses": sum(1 for x in used if x.split(":")[-1] == n)})
    for src, root in (("user", cfg), ("project", os.path.join(cwd, ".claude"))):
        for k, n, c in items_of(root):
            e = {"name": n, "kind": k, "source": src, "chars": c, "uses": sum(1 for x in used if x.split(":")[-1] == n), "override": ov.get(n)}
            (skills if k != "agent" else agents).append(e)
    known = {s["name"] for s in skills}
    for n in sorted(ov):
        if n not in known:
            skills.append({"name": n, "kind": "skill", "source": "builtin", "chars": None, "uses": sum(1 for x in used if x.split(":")[-1] == n), "override": ov[n]})
    for s in skills + agents:
        s["tokens_est"] = None if s["chars"] is None else s["chars"] // 4
    mcp = [{"name": n, "uses": tool_uses(u, "mcp__" + re.sub(r"[^A-Za-z0-9_-]", "_", n) + "__"), "tokens_est": None} for n in D.mcp_servers(cwd, cfg)]
    cons = [{"name": n, "uses": tool_uses(u, p), "tokens_est": None} for n, p in sorted(connectors(cwd, u).items())]
    return {"cwd": cwd, "days": days, "transcripts": u["transcripts"], "plugins": plugins, "skills": skills, "agents": agents, "mcp_servers": mcp,
            "claude_ai_connectors": cons, "connectors_disabled": st.get("disableClaudeAiConnectors") is True,
            "enable_tool_search": (st.get("env") or {}).get("ENABLE_TOOL_SEARCH") if isinstance(st.get("env"), dict) else None,
            "labels": {"chars/counts": "MEASURED", "tokens_est": "ESTIMATE (chars/4, descriptions loaded at startup)", "uses": "distinct names seen in transcripts (tools: call counts)"}}


def counts(inv):
    """Static loaded counts and description tokens from an inventory (skillOverrides respected)."""
    sk = [s for s in inv["skills"] if s.get("override") not in ("off",)]
    pl_sk = [s for s in inv["skills"] if s["source"] == "plugin"]
    chars = sum(s["chars"] or 0 for s in sk if s.get("override") in (None, "on")) + sum(a["chars"] or 0 for a in inv["agents"])
    return {"plugins": len(inv["plugins"]), "skills": len(sk), "plugin_skills": len(pl_sk), "agents": len(inv["agents"]), "mcp_servers": len(inv["mcp_servers"]),
            "claude_ai_connectors": 0 if inv["connectors_disabled"] else len(inv["claude_ai_connectors"]), "description_tokens_est": chars // 4}


def fmt_inventory(inv):
    o = [f"AAR context inventory for {inv['cwd']} ({inv['transcripts']} transcripts, last {inv['days']} days)"]
    for p in inv["plugins"]:
        o.append(f"plugin {p['name']}: items={p['items']} ~{p['tokens_est']} tok uses={p['uses']}" + ("" if p["installed"] else " (not installed)") + (" [hooks/mcp: usage not observable]" if p["opaque"] else ""))
    for s in inv["skills"] + inv["agents"]:
        o.append(f"{s['kind']} {s['name']} [{s['source']}{':' + s['plugin'] if s.get('plugin') else ''}]: " + ("n/a" if s["tokens_est"] is None else f"~{s['tokens_est']} tok") + f" uses={s['uses']}" + (f" override={s['override']}" if s.get("override") else ""))
    for m in inv["mcp_servers"]:
        o.append(f"mcp {m['name']}: calls={m['uses']}")
    for m in inv["claude_ai_connectors"]:
        o.append(f"claude.ai connector {m['name']}: calls={m['uses']}" + (" (disabled)" if inv["connectors_disabled"] else ""))
    o.append(f"ENABLE_TOOL_SEARCH={inv['enable_tool_search']} (unset: MCP tools are deferred)")
    o.append("totals [ESTIMATE]: " + json.dumps(counts(inv)))
    return "\n".join(o)


# ---- plan ----
def _match(name, names):
    return name in names or name.split("@")[0] in names


def make_plan(cwd, days=14, allow=(), keep=(), local=CUR):
    cwd = os.path.abspath(cwd)
    inv = inventory(cwd, days, local)
    st = merged(cwd, local)
    enough = inv["transcripts"] >= D.MIN_SESSIONS
    changes, protected = [], []

    def consider(name, why_not, change):
        """why_not: reason to protect (lifted by --allow), or None."""
        if _match(name, keep):
            return protected.append({"name": name, "why": "--keep"})
        if why_not and not _match(name, allow):
            return protected.append({"name": name, "why": why_not})
        if why_not:
            change["risk"] = "high: protected item, proposed only because of --allow (" + why_not + ")"
        changes.append(change)

    for p in inv["plugins"]:
        n = p["name"]
        if not p["items"] or not p["tokens_est"]:
            continue
        why = ("security plugin" if "security" in n.lower() else "aar itself" if n.split("@")[0] == "aar" else "attribution uncertain (not installed)" if not p["installed"]
               else "used in window" if p["uses"] else "usage not observable (hooks/mcp)" if p["opaque"] else None if enough else f"insufficient sample ({inv['transcripts']} transcripts)")
        consider(n, why, {"key": f"enabledPlugins.{n}", "path": ["enabledPlugins", n], "value": False, "reason": f"plugin unused in the last {days} days",
                          "evidence": {"uses": p["uses"], "tokens_est": p["tokens_est"], "transcripts": inv["transcripts"]}, "risk": "low: re-enable with `aar ctx restore`"})
    ov = st.get("skillOverrides") if isinstance(st.get("skillOverrides"), dict) else {}
    for s in inv["skills"]:
        if s["source"] not in ("user", "project") or s["kind"] != "skill" or not s["chars"] or ov.get(s["name"]) not in (None, "on"):
            continue
        n = s["name"]
        why = ("security skill" if "security" in n.lower() else "aar itself" if n.split(":")[-1].startswith("aar") else "used in window" if s["uses"] else None if enough else f"insufficient sample ({inv['transcripts']} transcripts)")
        consider(n, why, {"key": f"skillOverrides.{n}", "path": ["skillOverrides", n], "value": "name-only", "reason": f"{s['source']} skill unused in the last {days} days (name stays listed, description dropped)",
                          "evidence": {"uses": s["uses"], "tokens_est": s["tokens_est"], "transcripts": inv["transcripts"]}, "risk": "low: skill remains invocable by name"})
    cons = inv["claude_ai_connectors"]
    if cons and not inv["connectors_disabled"]:
        n = "claude.ai connectors"
        why = "used in window: " + ", ".join(c["name"] for c in cons if c["uses"]) if any(c["uses"] for c in cons) else None if enough else f"insufficient sample ({inv['transcripts']} transcripts)"
        consider(n, why, {"key": "disableClaudeAiConnectors", "path": ["disableClaudeAiConnectors"], "value": True, "reason": f"no claude.ai connector tool used in the last {days} days",
                          "evidence": {"uses": 0, "connectors": [c["name"] for c in cons], "tokens_est": None, "transcripts": inv["transcripts"]}, "risk": "medium: disables every claude.ai connector for this project"})
    b = rbytes(local_path(cwd)) if local is CUR else local
    return {"version": 1, "created": time.strftime("%FT%T"), "cwd": cwd, "target": local_path(cwd), "before_sha": sha(b), "days": days,
            "transcripts": inv["transcripts"], "changes": changes, "protected": protected,
            "estimate_tokens_saved": sum((c["evidence"].get("tokens_est") or 0) for c in changes),
            "note": "tokens are ESTIMATE (description chars/4); MCP/connector tool schemas are deferred by default and not counted"}


# ---- apply / restore ----
def check_change(c):
    """ValueError unless the change is one of the verified project-local keys with a valid value."""
    p, v = c.get("path"), c.get("value")
    if not (isinstance(p, list) and p and all(isinstance(x, str) and x for x in p)):
        raise ValueError(f"bad path in change {c.get('key')!r}")
    ok = {("enabledPlugins",): len(p) == 2 and v is False, ("skillOverrides",): len(p) == 2 and v in SKILL_MODES, ("disableClaudeAiConnectors",): v is True or v is False,
          ("env",): p == ["env", "ENABLE_TOOL_SEARCH"] and isinstance(v, str) and bool(ENV_TS.match(v)), ("promptCacheTtl",): v in TTLS, ("subagentPromptCacheTtl",): v in TTLS,
          ("model",): isinstance(v, str) and bool(v) and len(v) < 100, ("effortLevel",): v in EFFORTS, ("autoMemoryEnabled",): isinstance(v, bool)}.get((p[0],), False)
    if not ok or (len(p) > 1 and p[0] not in ("enabledPlugins", "skillOverrides", "env")) or (len(p) == 1 and p[0] in ("enabledPlugins", "skillOverrides", "env")):
        raise ValueError(f"change not allowed: {c.get('key')!r} = {v!r}")


def check_plan(plan):
    """PlanError unless plan is an object whose `changes` is a list of allowed change objects."""
    if not isinstance(plan, dict) or not isinstance(plan.get("changes"), list):
        raise PlanError("invalid plan: expected an object with a `changes` list")
    for c in plan["changes"]:
        if not isinstance(c, dict):
            raise PlanError("invalid plan: every change must be an object")
        try:
            check_change(c)
        except ValueError as e:
            raise PlanError(f"invalid plan: {e}")


def apply_plan(plan, cwd, yes, out=None):
    out = out or sys.stdout
    cwd = os.path.abspath(cwd)
    try:
        check_plan(plan)
    except PlanError as e:
        return err(str(e), 2)
    if plan.get("cwd") != cwd or plan.get("target") != local_path(cwd):
        return err(f"plan was made for {plan.get('cwd')}, current project is {cwd}")
    bad = unsafe_project(cwd)
    if bad:
        return err(bad)
    t = local_path(cwd)
    warn = not_ignored_warning(cwd)
    if warn:
        print("WARNING " + warn, file=sys.stderr)
    cur = rbytes(t)
    if sha(cur) != plan.get("before_sha"):
        return err("settings.local.json changed since the plan was created; make a new plan")
    try:
        obj = parse_obj(cur)
    except ValueError as e:
        return err(f"{e}; nothing written")
    for c in plan["changes"]:
        d = obj
        for k in c["path"][:-1]:
            if not isinstance(d.get(k), dict):
                d[k] = {}
            d = d[k]
        d[c["path"][-1]] = c["value"]
    new = (json.dumps(obj, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    if not plan["changes"] or new == cur:
        print("nothing to change", file=out)
        return 0
    diff = "".join(difflib.unified_diff((cur or b"").decode("utf-8").splitlines(True), new.decode("utf-8").splitlines(True), "a/settings.local.json" if cur is not None else "/dev/null", "b/settings.local.json"))
    print(diff, end="", file=out)
    if not yes:
        print(f"\n(dry run: nothing written; {len(plan['changes'])} change(s), ~{plan.get('estimate_tokens_saved', 0)} tokens est.; add --yes to apply; target {t})", file=out)
        return 0
    lk = lock(cwd)
    try:
        if not lk.locked:
            return err("could not take the profiles lock; nothing written")
        if rbytes(t) != cur:  # last re-check before writing
            return err("settings.local.json changed during apply; nothing written")
        return _write_applied(plan, cwd, t, cur, new, out)
    finally:
        lk.release()


def _write_applied(plan, cwd, t, cur, new, out):
    base = pdir(cwd)
    rid = time.strftime("%Y%m%dT%H%M%S") + f"-{int(time.time() * 1000) % 1000:03d}"
    d = os.path.join(base, rid)
    os.makedirs(d, mode=0o700, exist_ok=True)
    if cur is not None:
        wbytes(os.path.join(d, "settings.local.json.bak"), cur)
    man = {"id": rid, "target": t, "existed": cur is not None, "created_dir": not os.path.isdir(os.path.dirname(t)), "before_sha": sha(cur), "after_sha": sha(new), "mode": fmode(t), "plan": plan, "restored": False}
    A.atomic_write(os.path.join(d, "manifest.json"), json.dumps(man, indent=1, ensure_ascii=False) + "\n")
    wbytes(t, new, fmode(t))
    print(f"applied {len(plan['changes'])} change(s) to {t}; restore with: aar ctx restore --id {rid}", file=out)
    return 0


def err(msg, rc=1):
    print("ERROR " + msg, file=sys.stderr)
    return rc


def manifests(cwd):
    base, out = pdir(cwd), []
    for n in sorted(_ls(base)):
        m = D.jload(os.path.join(base, n, "manifest.json"))
        if isinstance(m, dict):
            out.append(m)
    return out


def find_manifest(cwd, rid=None):
    """Manifest by id, else the newest not-yet-restored one (the newest overall when all are restored)."""
    ms = [m for m in manifests(cwd) if rid is None or m["id"] == rid]
    return next((m for m in reversed(ms) if not m.get("restored")), ms[-1] if ms else None)


def restore(cwd, rid=None, force=False):
    cwd = os.path.abspath(cwd)
    bad = unsafe_project(cwd)
    if bad:
        return err(bad)
    lk = lock(cwd)
    try:
        if not lk.locked:
            return err("could not take the profiles lock; nothing changed")
        return _restore(cwd, rid, force)
    finally:
        lk.release()


def _restore(cwd, rid, force):
    m = find_manifest(cwd, rid)
    if not m:
        return err("no applied profile to restore for this project")
    if m.get("restored"):
        print(f"already restored ({m['id']})")
        return 0
    t = m["target"]
    if t != local_path(cwd):
        return err("manifest target does not match this project")
    cur = rbytes(t)
    if sha(cur) not in (m["after_sha"], m["before_sha"]) and not force:
        return err("settings.local.json was modified after apply; use --force to overwrite it with the backup")
    if m["existed"]:
        b = rbytes(os.path.join(pdir(cwd), m["id"], "settings.local.json.bak"))
        if b is None or sha(b) != m["before_sha"]:
            return err("backup missing or corrupt; nothing changed")
        wbytes(t, b, m.get("mode"))
    else:
        try:
            os.remove(t)
        except FileNotFoundError:
            pass
        except OSError as e:
            return err(f"cannot remove {t}: {e}")
        if m.get("created_dir"):
            try:
                os.rmdir(os.path.dirname(t))
            except OSError as e:
                if e.errno not in (errno.ENOTEMPTY, errno.EEXIST, errno.ENOENT):
                    return err(f"{t} removed but cannot remove its directory: {e}")
    m["restored"] = True
    A.atomic_write(os.path.join(pdir(cwd), m["id"], "manifest.json"), json.dumps(m, indent=1, ensure_ascii=False) + "\n")
    print(f"restored {t} ({'backup' if m['existed'] else 'file removed: it did not exist before'}; {m['id']})")
    return 0


def validate(cwd, plan=None, rid=None):
    cwd = os.path.abspath(cwd)
    m = find_manifest(cwd, rid)
    plan = (m or {}).get("plan") if plan is None else plan
    if plan is not None:
        check_plan(plan)
    now = inventory(cwd)
    st = merged(cwd)
    rc = 0
    print(f"after  (static): {json.dumps(counts(now))}")
    if m:
        b = rbytes(os.path.join(pdir(cwd), m["id"], "settings.local.json.bak")) if m["existed"] else None
        print(f"before (static): {json.dumps(counts(inventory(cwd, 14, b)))}  [local settings as of apply {m['id']}{' (restored)' if m.get('restored') else ''}]")
    for c in (plan or {}).get("changes", []):
        v = st
        for k in c["path"]:
            v = v.get(k) if isinstance(v, dict) else None
        ok = v == c["value"]
        rc = rc or (0 if ok else 1)
        print(f"{'OK  ' if ok else 'MISSING'} {c['key']} = {json.dumps(c['value'])} (effective: {json.dumps(v)})")
    if not plan:
        print("no plan/manifest: counts only")
    return rc


# ---- profiles ----
def profile_table():
    t = A.load_config()[0].get("profiles")  # defaults.json < AAR_HOME/config.json (validated by aarlib)
    return t if isinstance(t, dict) else {}


def profile_plan(name, cwd):
    t = profile_table()
    if name not in t:
        raise ValueError(f"unknown profile {name!r}; use {', '.join(sorted(t))}")
    cwd = os.path.abspath(cwd)
    ch = [{"key": k, "path": [k], "value": v, "reason": f"profile {name}", "evidence": {}, "risk": "low: reversible with `aar ctx restore`"} for k, v in t[name].items()]
    return {"version": 1, "created": time.strftime("%FT%T"), "cwd": cwd, "target": local_path(cwd), "before_sha": sha(rbytes(local_path(cwd))), "profile": name, "changes": ch, "estimate_tokens_saved": 0}


def launch_cmd(name, strict=False):
    t = profile_table()
    if name not in t:
        raise ValueError(f"unknown profile {name!r}; use {', '.join(sorted(t))}")
    p, c = t[name], ["claude"]
    if strict:  # --exec: values reach argv of a real process
        for k in ("model", "effortLevel"):
            if k in p and not (isinstance(p[k], str) and CLI_VAL.match(p[k])):
                raise PlanError(f"profile {name!r}: {k} {p[k]!r} is not a safe command-line value; refusing --exec")
    if "model" in p:
        c += ["--model", p["model"]]
    if "effortLevel" in p:
        c += ["--effort", p["effortLevel"]]
    return c


def load_plan(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except ValueError as e:
        raise PlanError(f"invalid plan: {path} is not valid JSON ({e})")


def main(argv):
    ap = argparse.ArgumentParser(prog="aar")
    sp = ap.add_subparsers(dest="cmd", required=True)
    proj = argparse.ArgumentParser(add_help=False)
    proj.add_argument("--project", default=os.getcwd(), help="project dir (default: cwd)")
    c = sp.add_parser("ctx", help="context profile: inventory|plan|apply|validate|restore")
    cs = c.add_subparsers(dest="sub", required=True)
    p = cs.add_parser("inventory", parents=[proj])
    p.add_argument("--json", action="store_true")
    p.add_argument("--days", type=int, default=14)
    p = cs.add_parser("plan", parents=[proj])
    p.add_argument("--days", type=int, default=14)
    p.add_argument("--allow", nargs="*", default=[], metavar="NAME")
    p.add_argument("--keep", nargs="*", default=[], metavar="NAME")
    p.add_argument("-o", "--output")
    p = cs.add_parser("apply", parents=[proj])
    p.add_argument("plan")
    p.add_argument("--yes", action="store_true")
    cs.add_parser("validate", parents=[proj]).add_argument("--plan")
    p = cs.add_parser("restore", parents=[proj])
    p.add_argument("--id")
    p.add_argument("--force", action="store_true")
    pr = sp.add_parser("profile").add_subparsers(dest="sub", required=True).add_parser("apply", parents=[proj])
    pr.add_argument("name")
    pr.add_argument("--yes", action="store_true")
    la = sp.add_parser("launch", parents=[proj])
    la.add_argument("name")
    la.add_argument("--print", action="store_true", help="print the command (default)")
    la.add_argument("--exec", action="store_true", help="exec claude with the profile flags")
    a = ap.parse_args(argv)
    cwd = os.path.abspath(a.project)
    try:
        if a.cmd == "launch":
            cmd = launch_cmd(a.name, a.exec and not a.print)
            if a.exec and not a.print:
                os.execvp(cmd[0], cmd)
            print(shlex.join(cmd))
            return 0
        if a.cmd == "profile":
            return apply_plan(profile_plan(a.name, cwd), cwd, a.yes)
        if a.sub == "inventory":
            inv = inventory(cwd, a.days)
            print(json.dumps(inv, indent=1, ensure_ascii=False) if a.json else fmt_inventory(inv))
            return 0
        if a.sub == "plan":
            txt = json.dumps(make_plan(cwd, a.days, a.allow, a.keep), indent=1, ensure_ascii=False) + "\n"
            if a.output:
                A.atomic_write(a.output, txt)
                print(f"plan written to {a.output}")
            else:
                print(txt, end="")
            return 0
        if a.sub == "apply":
            return apply_plan(load_plan(a.plan), cwd, a.yes)
        if a.sub == "validate":
            return validate(cwd, load_plan(a.plan) if a.plan else None)
        return restore(cwd, a.id, a.force)
    except PlanError as e:
        return err(str(e), 2)
    except (OSError, ValueError) as e:
        return err(str(e))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
