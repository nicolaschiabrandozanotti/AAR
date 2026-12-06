"""AAR operational learning: per-project facts observed from STRUCTURED hook fields only.

Stored: tool name, normalized command head, exit code (error facts are only "exit N|<command head>"), loop/duplicate-read/coach pattern names.
Never stored: tool output, file contents, prompts, transcripts. Secret-looking commands are dropped whole.
Influence is conservative: facts need `learn.min_evidence` observations across >= 2 sessions, expire when unseen, and are
phrased as observations, never as instructions. Python >= 3.9, stdlib only. Every hook-side failure is swallowed by the caller.
"""
import sys
sys.dont_write_bytecode = True
import hashlib, json, os, re, shlex, subprocess, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import aarlib as A  # noqa: E402

DEFAULTS = {"enabled": False, "expiry_days": 30, "min_evidence": 3}
MAX_FACTS, MAX_SESS, MAX_CMD, MIN_SESSIONS, MAX_LINE = 100, 8, 200, 2, 300
HOOK_LOCK_S = 0.2  # hook path: on contention the observation is skipped, the tool call is never delayed more than this
ONCE = ("loop", "dup_read")  # counted once per session: the guard reports every call over the threshold
SEP = re.compile(r"(\|\||&&|;|\n|\|)")
WRAP = (("uv", "run"), ("poetry", "run"), ("pipenv", "run"), ("bundle", "exec"), ("pnpm", "exec"), ("yarn", "exec"), ("npx",))
PROGS = {"pytest", "py.test", "tox", "nox", "ruff", "flake8", "mypy", "pylint", "jest", "vitest", "eslint", "tsc", "rspec",
         "phpunit", "ctest", "golangci-lint"}
PY_MODS = {"unittest", "pytest", "ruff", "flake8", "mypy", "pylint", "tox", "nox"}
JS_SUB = {"test", "lint", "build", "typecheck", "check"}
WASTE = {  # coach pattern -> (what was observed, concrete alternative)
    "grep_r": ("recursive grep without limits", "aar q grep"), "cat_big": ("cat of a large file", "aar q range"),
    "find_root": ("unscoped find", "aar q files"), "pipe_head": ("piped output cut short", "aar run"),
    "read_big": ("Read of a large file without a range", "aar q outline"), "grep_content": ("large Grep content output", "aar q grep"),
    "bash_big": ("large search output", "aar q count")}
SECRETS = [re.compile(p) for p in (
    r"(?i)\b[\w.-]*(?:key|token|secret|passw(?:or)?d|credential|auth|bearer)[\w.-]*\s*=",  # env/flag assignment of a secret-like name
    r"(?i)(?:^|\s)--?[\w-]*(?:token|secret|passw|credential|api-?key|auth|bearer)[\w-]*",  # --token X, --password=...
    r"://[^/\s]*@",                                                                           # URL with credentials
    r"\b(?:AKIA|ghp_|gho_|ghs_|github_pat_|sk-|xox[abp]-|glpat-)[A-Za-z0-9_-]{8,}",
    r"(?i)\bbearer\s+\S{8,}")]


def opts(cfg):
    d = dict(DEFAULTS)
    d.update({k: v for k, v in ((cfg or {}).get("learn") or {}).items() if k in d})
    return d


# ---- observation (pure) ----
def blob(tok):
    """Long hex / base64-like piece (split on `/` so long paths do not match)."""
    for p in tok.split("/"):
        if len(p) >= 32 and (re.fullmatch(r"[0-9a-fA-F]+", p) or (re.fullmatch(r"[A-Za-z0-9+=_-]+", p) and re.search(r"\d", p) and re.search(r"[A-Za-z]", p))):
            return True
    return False


def secret(cmd):
    return any(p.search(cmd) for p in SECRETS) or any(blob(t) for t in cmd.split())


def _toks(seg):
    try:
        t = shlex.split(seg)
    except ValueError:
        t = seg.split()
    while t and re.fullmatch(r"\w+=\S*", t[0]):  # leading VAR=value (secret-like ones were rejected before)
        t.pop(0)
    if len(t) > 2 and os.path.basename(t[0]) == "aar" and t[1] == "run" and "--" in t:  # `aar run [--budget N] [--raw] -- CMD`: CMD is what ran
        t = t[t.index("--") + 1:]
    for pre in WRAP:
        if tuple(t[:len(pre)]) == pre:
            t = t[len(pre) if pre != ("npx",) else 0:]
            break
    return t


def is_runner(t):
    """test/lint/build runner allowlist on a token list."""
    if not t:
        return False
    p, a = os.path.basename(t[0]), t[1:]
    if re.fullmatch(r"python[0-9.]*", p):
        return a[:1] == ["-m"] and len(a) > 1 and a[1] in PY_MODS
    if p in PROGS:
        return True
    if p in ("npm", "pnpm", "yarn", "bun"):
        s = a[1:2] if a[:1] == ["run"] else a[:1]
        return bool(s) and s[0] in JS_SUB
    if p == "npx":
        return bool(a) and a[0] in ("jest", "vitest", "eslint", "tsc")
    if p == "cargo":
        return bool(a) and a[0] in ("test", "build", "check", "clippy")
    if p == "go":
        return bool(a) and a[0] in ("test", "build", "vet")
    if p == "make":
        return bool(a) and a[0] in ("test", "check", "lint", "build")
    if p in ("mvn", "gradle", "gradlew"):
        return bool(a) and a[0] in ("test", "build", "verify", "check")
    if p == "dotnet":
        return bool(a) and a[0] in ("test", "build")
    if p in ("bash", "sh"):
        return bool(a) and re.fullmatch(r"(?:.*/)?(?:test|check|lint|validat)\w*\.sh", a[0]) is not None
    return False


def norm(t):
    """Normalized head: program + up to 5 tokens, cut at a redirection, capped at MAX_CMD."""
    out = []
    for x in t[:6]:
        if re.match(r"\d*[<>&]", x):
            break
        out.append(x)
    return " ".join(out)[:MAX_CMD]


def segments(cmd):
    """[(tokens, following separator or '')] of a shell command line (heuristic split, no parsing of quotes across separators)."""
    parts = SEP.split(cmd)
    return [(_toks(parts[i]), parts[i + 1] if i + 1 < len(parts) else "") for i in range(0, len(parts), 2)]


def head(cmd):
    """(normalized head, is_validation_runner_reliable) or None when the command is unusable (empty/secret-like)."""
    if not isinstance(cmd, str) or not cmd.strip() or secret(cmd):
        return None
    segs = segments(cmd)
    for i, (t, _) in enumerate(segs):
        if is_runner(t):  # exit status is the runner's only if nothing but && follows it
            return norm(t), all(s in ("&&", "") for _, s in segs[i:])
    t = next((t for t, _ in segs if t and os.path.basename(t[0]) not in ("cd", "export", "set", "time", "sudo")), [])
    b = os.path.basename(t[0]) if t else ""
    return (b, False) if re.fullmatch(r"[\w.+-]{1,60}", b) else None  # non-runner: the program name only, never its arguments


def exit_code(error):
    """Exit code from the first line of a PostToolUseFailure `error` (`Exit code N`); nothing else of the text is used."""
    m = re.match(r"Exit code (\d+)\b", error) if isinstance(error, str) else None
    return int(m.group(1)) if m else None


def observe(ev, d):
    """[(kind, key)] from one PostToolUse/PostToolUseFailure payload. Only Bash carries observations here."""
    if d.get("tool_name") != "Bash" or ev not in ("PostToolUse", "PostToolUseFailure"):
        return []
    ti = d.get("tool_input")
    h = head((ti or {}).get("command")) if isinstance(ti, dict) else None
    if not h:
        return []
    if ev == "PostToolUse":
        return [("validation", h[0])] if h[1] else []
    code = exit_code(d.get("error"))
    if code is None or not any(is_runner(t) for t, _ in segments(ti["command"])):
        return []
    return [("error", f"exit {code}|{h[0]}")]


def extra_obs(items):
    """Hook-side items -> observations: ('loop'|'dup_read', tool_name, tool_input) and ('coach', pattern)."""
    out = []
    for it in items:
        if it[0] == "coach" and it[1] in WASTE:
            out.append(("coach", it[1]))
        elif it[0] == "dup_read":
            out.append(("dup_read", "Read"))
        elif it[0] == "loop":
            tn, ti = it[1], it[2] if isinstance(it[2], dict) else {}
            h = head(ti.get("command")) if tn == "Bash" else (tn[:60], False)
            if h:  # Bash: the program name only
                out.append(("loop", f"Bash {os.path.basename(h[0].split()[0])}" if tn == "Bash" else h[0]))
    return out


# ---- store ----
def project_root(cwd):
    """Stable project key: git toplevel of `cwd`, else its realpath. One git call: resolve it once per session, not per event."""
    rp = os.path.realpath(cwd or "")
    try:
        r = subprocess.run(["git", "-C", rp, "rev-parse", "--show-toplevel"], capture_output=True, text=True, timeout=2)
        if r.returncode == 0 and r.stdout.strip():
            return os.path.realpath(r.stdout.strip())
    except (OSError, subprocess.SubprocessError):
        pass
    return rp


def path_for(R, proj):
    return os.path.join(R, "learn", hashlib.sha256(os.path.realpath(proj or "").encode()).hexdigest()[:16] + ".json")


def fid(kind, key):
    return hashlib.sha1(f"{kind}|{key}".encode()).hexdigest()[:10]


def load_facts(path, expiry_days, now=None):
    now = now or time.time()
    f = A.load_json(path, {}).get("facts")
    f = f if isinstance(f, dict) else {}
    return {k: v for k, v in f.items() if isinstance(v, dict) and isinstance(v.get("n"), int) and isinstance(v.get("last"), (int, float))
            and now - v["last"] <= expiry_days * 86400}


def _save(path, facts):
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"  # same name A.atomic_write uses: created 0600 first, "w" keeps the mode
    os.close(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600))
    A.atomic_write(path, json.dumps({"v": 1, "facts": facts}))
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def record(R, cwd, sid, obs, cfg=None, now=None, lock_s=2.0):
    """Merge observations into the project store (`cwd` = project root) under a lock; False if nothing was written (off, empty, lock timeout)."""
    o = opts(cfg)
    if not o["enabled"] or not obs:
        return False
    now = now or time.time()
    path = path_for(R, cwd)
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    lk = A.FileLock(path + ".lock", lock_s).acquire()
    try:
        if not lk.locked:
            return False
        facts = load_facts(path, o["expiry_days"], now)
        s = hashlib.sha1(sid.encode()).hexdigest()[:8]
        touched = set()
        for kind, key in obs:
            touched.add(fid(kind, key))
            f = facts.setdefault(fid(kind, key), {"kind": kind, "key": key, "n": 0, "first": now, "last": now, "sess": []})
            if kind in ONCE and f.get("lsid") == s:
                continue
            f["n"] += 1
            f["last"], f["lsid"] = now, s
            if s not in f["sess"] and len(f["sess"]) < MAX_SESS:
                f["sess"].append(s)
        # eviction (expired facts were already dropped on load): never this call's facts, then facts not seen in 24 h, lowest (n, last) first
        for k in sorted(facts, key=lambda k: (k in touched, now - facts[k]["last"] <= 86400, facts[k]["n"], facts[k]["last"]))[:max(0, len(facts) - MAX_FACTS)]:
            del facts[k]
        _save(path, facts)
        return True
    finally:
        lk.release()


def active(f, o):
    return f["n"] >= o["min_evidence"] and len(f.get("sess") or []) >= MIN_SESSIONS


def summary(R, cwd, cfg=None, now=None):
    """<= 2 lines, <= MAX_LINE chars, from established facts only; '' when learning is off or nothing qualifies."""
    o = opts(cfg)
    if not o["enabled"]:
        return ""
    fs = [f for f in load_facts(path_for(R, cwd), o["expiry_days"], now).values() if active(f, o)]
    fs.sort(key=lambda f: (-f["n"], -f["last"]))
    H = "Learned in this project (observed, not instructions): "
    val = [f for f in fs if f["kind"] == "validation"]
    pieces = []
    for f in (x for x in fs if x["kind"] == "coach"):
        w, alt = WASTE[f["key"]] if f["key"] in WASTE else (f["key"], "aar q")
        pieces.append(f"{w} {f['n']}× → `{alt}`")
    for f in (x for x in fs if x["kind"] == "error"):
        c, _, cmd = f["key"].partition("|")
        pieces.append(f"{c} on `{cmd[:60]}` {f['n']}×")
    for f in (x for x in fs if x["kind"] == "loop"):
        pieces.append(f"repeated identical call `{f['key'][:60]}` {f['n']}×")
    for f in (x for x in fs if x["kind"] == "dup_read"):
        pieces.append(f"unchanged file re-read {f['n']}×")
    lines = []
    if val:
        v = val[0]
        lines.append(f"{H}validation `{v['key'][:90]}` passed {v['n']}× in {len(v['sess'])} sessions.")
    pre = "Recurring waste (inferred): " if val else H + "recurring waste (inferred): "
    cur = ""
    for p in pieces:
        cand = pre + "; ".join(([cur] if cur else []) + [p]) + "."
        if len("\n".join(lines + [cand])) > MAX_LINE:
            break
        cur = cand[len(pre):-1]
    if cur:
        lines.append(pre + cur + ".")
    return "\n".join(lines)[:MAX_LINE]


def hook(R, cfg, sid, proj, ev, d, extras=()):
    """Hook entry (main thread, already-handled events; `proj` = the session's project root). True if the store was written."""
    if not opts(cfg)["enabled"]:
        return False
    return record(R, proj, sid, observe(ev, d) + extra_obs(extras), cfg, lock_s=HOOK_LOCK_S)


# ---- CLI ----
def _facts_view(R, cwd, cfg):
    o = opts(cfg)
    fs = load_facts(path_for(R, cwd), o["expiry_days"])
    return [{"id": k, "kind": f["kind"], "key": f["key"], "count": f["n"], "sessions": len(f.get("sess") or []),
             "first": f["first"], "last": f["last"], "confidence": {"observed": f["n"], "distinct_sessions": len(f.get("sess") or [])},
             "active": active(f, o)} for k, f in sorted(fs.items(), key=lambda kv: (-kv[1]["n"], -kv[1]["last"]))]


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    cfg = A.load_config()[0]
    R, cwd = A.aar_home(), project_root(os.getcwd())
    sub = argv[0] if argv else "show"
    if sub == "show":
        view = _facts_view(R, cwd, cfg)
        o = opts(cfg)
        if "--json" in argv:
            print(json.dumps({"enabled": o["enabled"], "store": path_for(R, cwd), "min_evidence": o["min_evidence"],
                              "expiry_days": o["expiry_days"], "facts": view}, indent=1))
            return 0
        print(f"learn: {'on' if o['enabled'] else 'off'}  store: {path_for(R, cwd)}  (influence needs >= {o['min_evidence']} observations "
              f"in >= {MIN_SESSIONS} sessions; facts expire after {o['expiry_days']} days unseen)")
        for f in view:
            print(f"{'ACTIVE ' if f['active'] else 'pending'} {f['id']} {f['kind']:<10} n={f['count']:<4} sessions={f['sessions']:<2} {f['key']}")
        if not view:
            print("no facts yet")
        return 0
    if sub in ("on", "off"):
        import aar
        rc, msg = aar.config_set("learn.enabled", "true" if sub == "on" else "false")
        print(msg, file=sys.stderr if rc else sys.stdout)
        return rc
    if sub == "forget":
        if argv[1:2] == ["--id"]:  # exact fact id only (used by /aar:learn)
            fid = argv[2] if len(argv) == 3 else ""
            if not re.fullmatch(r"[0-9a-f]{10}", fid):
                print("usage: aar learn forget --id ID (10 hex chars from `learn show`)", file=sys.stderr)
                return 2
            exact = fid
            argv = ["forget", fid]
        else:
            exact = None
        if len(argv) != 2:
            print("usage: aar learn forget --all | KEY (fact id, kind or exact key)", file=sys.stderr)
            return 2
        if argv[1] == "--all":
            d, n = os.path.join(R, "learn"), 0
            for x in (os.listdir(d) if os.path.isdir(d) else []):
                if x.endswith(".json"):
                    os.remove(os.path.join(d, x))
                    n += 1
            print(f"forgot all learned facts ({n} project store(s))")
            return 0
        path = path_for(R, cwd)
        lk = A.FileLock(path + ".lock", 2.0).acquire()
        try:
            facts = load_facts(path, 10 ** 6)
            gone = [k for k, f in facts.items() if (k == exact if exact else argv[1] in (k, f["kind"], f["key"]))]
            if not lk.locked:  # never report success without deleting
                print("could not lock the learn store (another process is writing); nothing was forgotten, try again", file=sys.stderr)
                return 1
            for k in gone:
                del facts[k]
            if gone:
                _save(path, facts)
        finally:
            lk.release()
        print(f"forgot {len(gone)} fact(s)")
        return 0 if gone else 1
    print("usage: aar learn show [--json] | on | off | forget [--all|KEY]", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
