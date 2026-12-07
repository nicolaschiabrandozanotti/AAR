#!/usr/bin/env python3
"""AAR policy hook (fail-open: any error exits 0 without output). Dispatches on hook_event_name.

All state lives in R/state/<sid>/*.json (R = AAR_HOME) and is updated under one lock per session.
Requires Python >= 3.9, stdlib only.
"""
import sys
sys.dont_write_bytecode = True  # never write __pycache__ into the (read-only or versioned) plugin dir
import fnmatch, glob, hashlib, json, os, re, shutil, sys, tempfile, time

try:
    import aarlib as A
except Exception:  # broken install: never block the session
    sys.exit(0)

HERE = A.HERE
R = A.aar_home()
HOME_CLAUDE = os.path.realpath(A.config_dir()) + os.sep  # the Claude Code config dir (skills/, agents/, settings*.json, ...)
CLI = f'python3 "{os.path.join(HERE, "aar.py")}"'
LEVELS = ["HEALTHY", "MONITOR", "WARNING", "CRITICAL", "EXHAUSTED"]
CHECKS = ("handoff", "instruction", "scope", "compaction", "recall", "recovery")
HANDOFF_TYPES = {"scout", "researcher", "worker", "implementer", "reviewer", "auditor"}
HANDOFF_RE = re.compile(r"(?m)^\s*status:\s*(PASS|REWORK|BLOCKED|PARTIAL)\b")
# markdown-decorated status line (`**status: X**`, `status: **X**`, `- status: X`, any case), accepted in the first 15 lines only
HANDOFF_MD = re.compile(r"(?mi)^[\s>*_`#-]*status[*_`]*\s*:\s*[*_`]*\s*(PASS|REWORK|BLOCKED|PARTIAL)\b")
# reviewer/auditor verdict line (`VERDICT: PASS`, `**Verdict:** NO BLOCKER`), first 15 lines only; mapped to a status by VERDICT_MAP
HANDOFF_VERDICT = re.compile(r"(?mi)^[\s>*_`#-]*(?:[\w.']+[*_`]*\s*[:,\u2014\u2013-][\s*_`]*)?verdict[*_`]*\s*:\s*[*_`]*\s*(NO\s+BLOCKERS?|PASS|FAIL|REWORK|BLOCKED|PARTIAL)\b(?![ \t]+PASS\b)")
VERDICT_MAP = {"PASS": "PASS", "NO BLOCKER": "PASS", "NO BLOCKERS": "PASS", "FAIL": "REWORK", "REWORK": "REWORK", "BLOCKED": "BLOCKED", "PARTIAL": "PARTIAL"}
# one-word salutation before the status (`Alex: status PARTIAL.`, `**Alex**, status: PASS`); the colon after `status` is optional only here
HANDOFF_SAL = re.compile(r"(?mi)^[\s>*_`#-]*[\w.']+[*_`]*\s*[:,\u2014\u2013-][\s*_`]*status[*_`]*(?:\s*:|\s)\s*[*_`]*\s*(PASS|REWORK|BLOCKED|PARTIAL)\b")
# status inline after a preamble (`Report for X (id). status: PARTIAL. ...`): recoverable, but a format deviation of the agent contract
HANDOFF_INLINE = re.compile(r"(?im)\bstatus\s*:\s*[*_`]*\s*(PASS|REWORK|BLOCKED|PARTIAL)\b(?=[ \t*_`]*(?:[.;,!)\]]|$))")  # a statement ending there, not prose (`my status: PASS is great`)
SENT_RE = re.compile(r"AAR-T-[0-9a-f]{6}")
ERR_RE = re.compile(r"error|rechaz|reject|not found|no such|unknown agent|stopped|failed|inexistente", re.I)
MODES = ("normal", "compact", "caveman", "caveman-lite", "precision")
ROLES = ("scout", "researcher", "worker", "implementer", "reviewer", "auditor")
PLUGIN_ROOT = os.path.dirname(HERE)
EDIT_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
BUDGET_TOOLS = ("Read", "Grep", "Glob", "Bash", "WebFetch", "WebSearch", "Agent", "Task")
DOC_DIRS = {"docs", "specs", "openspec", ".specify", "plans", "superpowers"}
DOC_EXT = (".md", ".mdx", ".txt")
CODE_EXT = (".py", ".js", ".ts", ".tsx", ".jsx", ".mjs", ".cjs", ".go", ".rs", ".java", ".kt", ".c", ".h", ".cpp",
            ".hpp", ".cs", ".rb", ".php", ".swift", ".sh", ".sql", ".vue", ".svelte", ".scala")
AGENT_MSG = re.compile(r'\s*<agent-message from="([^"]+)"')
MCP_WRITE = re.compile(r"write|edit|create|update|delete|remove|publish|send|post|upload|reply|resolve|pin|unpin|copy|move"
                       r"|batch|str_replace|db_write|trash|archive", re.I)  # matched on the last name segment
SEG = re.compile(r"\|\||&&|\|&|[;|\n]|(?<![>&<])&(?![>&])")  # also single `&` and `|&`; not `2>&1`, `&>`, `>&`
REDIR = re.compile(r"(?<![<>])\d*>(?:[>|]?(?![&>])|&(?=\s*[^\s;|&<>()\d-]))\s*([^\s;|&<>()]+)")  # `>&WORD` (WORD not a digit or `-`) is a file redirect; `>&2`, `2>&1`, `>&-` are not
SELF_RT = re.compile(r"(?:^|[\s;&|/])aar(?:\.py)?[\"']?\s+(?:allow-edit|deny-edit|on|off|config\s+set)\b", re.I)
SELF_FLAG = re.compile(r"(?<![\w-])(OFF|ALLOW_EDIT|ALLOW_MAIN_EDIT)\b")
SELF_VERB = re.compile(r"\b(touch|rm|tee|mv|cp)\b|>")
# shortcut: heuristic telemetry only (never denies); misses scripts run from files, aliases, `python -I -`, variable-built paths
INTERP = re.compile(r"(?:^|[\s;&|(])(?:python[0-9.]*\s+(?:-c\b|-(?=[\s<]|$))|(?:node\s+-e|perl\s+-e|ruby\s+-e)\b)")
INTERP_WRITE = re.compile(r"open\([^)]*[\"'][wax]b?\+?[\"']|\.write_(?:text|bytes)\(|\.(?:write|append)File(?:Sync)?\(|"
                          r"\bFile\.(?:write|open)\(|\bopen\s*\(?\s*\w*\s*,\s*[\"']>")
SED_I = re.compile(r"-[A-Za-z]*i|--in-place")

EV_KEYS = ("enforcement_blocks", "policy_violations", "post_handoff_edits")
VIOL_FAIL = 3   # policy_violations per session that turn canary instruction into FAIL (possible drift)
HANDED = ("implementer", "worker")  # a return from these makes later main-thread writes "post-handoff"

CFG = {}        # effective config (aarlib.load_config)
TURN = 0        # st["turns"] when the invocation started: stamped on checks so STALE can be computed in turns
LOCK = None     # state writes are skipped unless the session lock was obtained (LOCK.locked)
FILES = {}      # path -> (obj, snapshot) flushed at exit when changed
EV = {}         # state/<sid>/events.json counters (separate from canary: enforcement is not context degradation)


def save(path, data):
    if LOCK and LOCK.locked:
        A.atomic_write(path, json.dumps(data))


def load(path, default):
    try:
        with open(path) as f:
            v = json.load(f)
        return v if isinstance(v, type(default)) else default
    except Exception:
        return default


def get(sdir, name, default):
    """Load a state dict; corrupt/non-dict JSON -> default and forced rewrite."""
    path = os.path.join(sdir, name)
    snap = json.dumps(default)
    try:
        with open(path) as f:
            v = json.load(f)
        if not isinstance(v, dict):
            raise ValueError
        snap = json.dumps(v)
    except FileNotFoundError:
        v = default
    except Exception:
        v, snap = default, None
    FILES[path] = (v, snap)
    return v


def flush():
    for path, (v, snap) in FILES.items():
        if json.dumps(v) != snap:
            save(path, v)


def lock(sdir):
    global LOCK
    LOCK = A.FileLock(os.path.join(sdir, ".lock"), 1.0).acquire()


def out(event, ctx):
    NOTES.append(ctx)  # printed once, merged, by emit()


def setc(cn, name, status, detail="", phase="run"):
    cur = cn["checks"].get(name) or {}
    # a FAIL nobody was told about yet is not overwritten by a PASS
    if status in ("PASS", "FORMAT") and cur.get("status") == "FAIL" and cn.get("notified", {}).get(name) != cur.get("ts"):
        return
    cn["checks"][name] = {"status": status, "ts": time.time(), "phase": phase, "detail": detail, "turn": TURN}


def resolve(p, cwd):
    p = os.path.expandvars(os.path.expanduser(p))
    return os.path.realpath(p if os.path.isabs(p) else os.path.join(cwd or "", p))


def unset_plain_var(x, cmd):
    """True only when expanding ~ and the environment leaves nothing but plain `$VAR`/`${VAR}` references AND none of those
    names is assigned in the same command (`VAR=`, `export VAR=`, `read VAR`, `for VAR in`): the hook then simply lacks the
    information. Command substitution, backticks and anything else that remains in the path are not plain."""
    e = os.path.expandvars(os.path.expanduser(x))
    if "$" not in e or "`" in e:
        return False
    rest = re.sub(r"\$(\w+|\{\w+\})", "", e)
    if "$" in rest or "`" in rest:
        return False
    for n in re.findall(r"\$(\w+|\{\w+\})", e):
        n = n.strip("{}")
        if re.search(r"(?<![\w$])%s=|\bread\s+(?:-\w+\s+)*(?:\w+\s+)*%s\b|\bfor\s+%s\s+in\b" % (n, n, n), cmd):
            return False
    return True


def override_active(path):
    """Override file holds an expiry epoch; expired/invalid ones are deleted."""
    try:
        with open(path) as f:
            exp = float(f.read().strip())
    except FileNotFoundError:
        return False
    except Exception:
        exp = 0
    if exp > time.time():
        return True
    try:
        os.remove(path)
    except OSError:
        pass
    return False


TMP_ROOTS = ("/tmp", "/var/tmp")
_MKT0 = r"mktemp(?:\s+(?:-d|--directory))*(?:\s+(?:-t\s+[\w.-]*X{3,}[\w.-]*|(?:/tmp/|/var/tmp/)[\w.-]*X{3,}[\w.-]*))?(?:\s+(?:-d|--directory))*"  # no -p/--tmpdir, no relative template
_MKT = r"(?:\$\(\s*" + _MKT0 + r"\s*\)|`\s*" + _MKT0 + r"\s*`)"
MKT_DEST = re.compile(r"^\$(\w+|\{\w+\})((?:/[^$`]*)?)$")


def temp_dest(x, rp, cmd, cwd):
    """True only when the Bash write destination is provably a temp location: a resolved path under /tmp, /var/tmp, the system temp dir
    or $TMPDIR (and not inside the project cwd), or a plain `$VAR/...` whose only assignment in the command is a safe `mktemp`.
    Code extensions are never temp-exempt; `..` in the unexpanded part is not provable."""
    if rp.lower().endswith(CODE_EXT) or is_instr(rp) or rp.startswith(HOME_CLAUDE) or any(
            rp.startswith(os.path.realpath(r) + os.sep) for r in (R, HERE)):
        return False
    if re.search(r"(?<![\w$])TMPDIR\+?=|\b(?:export|declare|typeset|readonly|local)\b[^;&|\n]*\bTMPDIR\b", cmd):
        return False  # unexpanded text or a changed TMPDIR: not provable
    m = MKT_DEST.match(x)
    if m:
        n = m.group(1).strip("{}")
        return (".." not in m.group(2) and len(re.findall(r"(?<![\w$])%s=" % n, cmd)) == 1
                and not re.search(r"(?<![\w$])%s\+=|\bprintf\s+-v\s+%s\b|\b(?:declare|typeset|local|export|readonly)\b[^;&|\n]*(?<![\w$])%s\b" % (n, n, n), cmd)
                and bool(re.search(r"(?<![\w$])%s=([\"']?)%s\1" % (n, _MKT), cmd))
                and not re.search(r"\bread\s+(?:-\w+\s+)*(?:\w+\s+)*%s\b|\bfor\s+%s\s+in\b" % (n, n), cmd))
    if "$" in rp or "`" in rp:
        return False  # still unexpanded after resolving: not provable
    roots = {os.path.realpath(r) for r in TMP_ROOTS + (tempfile.gettempdir(), os.environ.get("TMPDIR") or "/tmp")}
    base = os.path.realpath(cwd) if cwd else ""
    return (any(rp.startswith(r + os.sep) for r in roots if r != os.sep)
            and not (base and (rp == base or rp.startswith(base + os.sep))))


def doc_exempt(rp, cwd):
    if not rp.lower().endswith(DOC_EXT):
        return False
    b = os.path.basename(rp)
    if b.upper().startswith(("README", "CHANGELOG")) or b.lower().endswith(".plan.md") or (fnmatch.fnmatchcase(b.lower(), "checkpoint*.md") and ".claude" not in rp.split(os.sep)):  # never inside a project-level .claude dir (commands/agents/skills)
        return True
    base = os.path.realpath(cwd) if cwd else ""
    rel = os.path.relpath(rp, base) if base and rp.startswith(base + os.sep) else rp
    return bool(DOC_DIRS & set(os.path.dirname(rel).split(os.sep)))


def is_instr(rp):
    """<config dir>/skills/** and agents/**: global instructions."""
    return rp.startswith(HOME_CLAUDE) and rp[len(HOME_CLAUDE):].split(os.sep)[0] in ("skills", "agents")


def exempt(rp, cwd, sdir, scratch=None):
    """scratch = scratchpad_dir from the hook input (exact session dir); without it there is no scratch exemption."""
    if override_active(os.path.join(R, "ALLOW_MAIN_EDIT")) or override_active(os.path.join(sdir, "ALLOW_EDIT")):
        return True
    hc = HOME_CLAUDE.rstrip(os.sep)
    if rp == os.path.join(os.path.realpath(sdir), "checkpoint.md"):  # the CTX notice asks the orchestrator to write it
        return True
    if (rp.startswith(os.path.realpath(R) + os.sep) or rp.startswith(os.path.realpath(HERE) + os.sep)
            or (os.path.dirname(rp) == hc and fnmatch.fnmatch(os.path.basename(rp), "settings*.json"))):
        return False
    if is_instr(rp):
        return False
    if rp.startswith(HOME_CLAUDE):  # plugins/hooks/code/instructions of the config dir are never exempt
        rel = rp[len(HOME_CLAUDE):]
        if rel.split(os.sep)[0] in ("plugins", "hooks") or rel == "CLAUDE.md" or rp.lower().endswith(CODE_EXT):
            return False
    return (doc_exempt(rp, cwd) or rp.startswith(HOME_CLAUDE)
            or bool(scratch and rp.startswith(os.path.realpath(scratch) + os.sep)))


def in_scope(rp, cwd, globs):
    base = os.path.realpath(cwd or ".")
    for g in globs:
        g = os.path.expanduser(str(g))
        gp = (g if os.path.isabs(g) else os.path.join(base, g)).rstrip("/")
        # shortcut: fnmatch '*' also crosses '/', so globs are slightly permissive; upgrade to pathlib/glob if it matters
        if fnmatch.fnmatch(rp, gp) or fnmatch.fnmatch(rp, gp.replace("/**/", "/")) or rp.startswith(gp + os.sep):
            return True
    return False


_SPECIAL = "<>|;&()"
ARITH_RE = re.compile(r"\$\(\([^()]*\)\)")  # $(( ... )): `<<` there is a shift, not a heredoc
HERE_RE = re.compile(r"(?<!<)<<(?!<)(-?)\s*(['\"]?)([\w.-]+)\2")
PREFIX_WORDS = ("sudo", "command", "env", "nohup", "xargs", "time", "nice", "exec", "stdbuf", "setsid", "ionice", "builtin")


def _mask(s, nl=True, q=""):
    """(s with shell-special characters inside quotes replaced by \\x01, open quote). Same length as s."""
    o, esc = [], False
    for c in s:
        if esc:
            o.append("\x01" if not q and c in _SPECIAL else c)
            esc = False
        elif c == "\\" and q != "'":
            o.append(c)
            esc = True
        elif q:
            if c == q:
                q = ""
                o.append(c)
            else:
                o.append("\x01" if c in _SPECIAL or (nl and c == "\n") else c)
        else:
            if c in "'\"":
                q = c
            o.append(c)
    return "".join(o), q


def strip_heredocs(cmd):
    """cmd without heredoc bodies and terminator lines (`<<X`, `<<'X'`, `<<-X`); quoted text is not scanned for markers."""
    out_, pend, q = [], [], ""
    for line in cmd.split("\n"):
        if pend:
            t, dash = pend[0]
            if (line.strip("\t") if dash else line.rstrip("\r")) == t:
                pend.pop(0)
            continue
        out_.append(line)
        m, q = _mask(line, False, q)
        m = ARITH_RE.sub(lambda x: " " * len(x.group(0)), m)
        pend += [(x.group(3), x.group(1) == "-") for x in HERE_RE.finditer(m)]
    return "\n".join(out_)


def segments(cmd):
    """[(words, sep_before, text)] of the command after dropping heredoc bodies; separators and redirects inside quotes are inert.
    shortcut: no subshell/$(...)/backtick parsing; `time`/env prefixes skipped."""
    cmd = strip_heredocs(cmd)
    m = _mask(cmd)[0]
    res, pos, sep = [], 0, ""
    for x in list(SEG.finditer(m)) + [None]:
        end = x.start() if x else len(cmd)
        text = cmd[pos:end]
        clean = text
        for r in reversed(list(REDIR.finditer(m[pos:end]))):  # redirects are not words (matched on the quote-masked text)
            clean = clean[:r.start()] + " " + clean[r.end():]
        try:
            import shlex  # lazy: only Bash PreToolUse needs it
            w = shlex.split(clean)
        except ValueError:
            w = text.split()
        w = _strip_prefix(w)
        res.append((w, sep, text))
        if x:
            pos, sep = x.end(), x.group(0)
    return res


CD_ARG = re.compile(r"""cd\s+(\S+|"[^"]*"|'[^']*')""")
CD_WORD = re.compile(r"(?<![\w./-])(?:cd|pushd|popd|chdir)(?![\w.-])")
# only builtins and reserved words (and functions, which need one of these to be defined) can change the shell's cwd; externals cannot
SHELL_WORDS = frozenset("""alias bg bind break builtin caller cd command compgen complete compopt continue declare dirs disown echo enable eval exec exit
    export false fc fg getopts hash help history jobs kill let local logout mapfile popd printf pushd pwd read readarray readonly return set shift
    shopt source suspend test times trap true type typeset ulimit umask unalias unset wait . : [ if then else elif fi case esac for select while
    until do done in function time coproc { } ! [[ ]]""".split())
SAFE_WORDS = frozenset(("echo", "printf", "true", "false", ":", "test", "[", "pwd"))
CD_ENV = re.compile(r"CDPATH|cdable_vars|cdspell|\bshopt\b")


def cd_base(cmd, cwd):
    """Directory the relative write targets of `cmd` resolve against: the session cwd, unless the command STARTS with literal
    `cd DIR [&& cd DIR]... && ...` (only `&&`: a failed cd then stops everything, so a write that runs happened in DIR). Resolution only: the
    caller still judges the resolved path. Anything not provable returns cwd, the pre-1.3.1 behaviour: a shell other than bash ($SHELL), variables, substitution, globs, options,
    `;`/`||`/`|`/`&`/newline after the cd, subshell/braces, any other cd/pushd/popd, a later command word that is not a plain token (`c""d`, `$x`,
    `x=c`) or is a shell builtin/keyword other than echo/printf/true/false/:/test/[/pwd (`trap`, `mapfile -C`, `eval`...), shell -c, CDPATH (so a relative DIR must start with ./ or ../), and any symlink in the cd path (bash cd is logical,
    realpath is physical: `cd lnk/..` lands elsewhere).
    shortcut: a DIR that does not exist is still joined (the cd fails and nothing after it runs)."""
    ccs = os.environ.get("CLAUDE_CODE_SHELL")  # overrides $SHELL for the Bash tool
    if not cwd or os.path.basename(os.environ.get("SHELL", "")) != "bash" or (ccs and os.path.basename(ccs) != "bash") or CD_ENV.search(cmd) or os.environ.get("CDPATH"):
        return cwd  # only bash cd semantics are modelled (zsh precommand modifiers/builtins could hide a cd)
    segs, cur, n = segments(cmd), cwd, 0
    while n < len(segs):
        m = CD_ARG.fullmatch(segs[n][2].strip())
        if not m:
            break
        d = m.group(1)
        q = d[0] in "\"'"
        d = d[1:-1] if q else d
        if (n and segs[n][1] != "&&") or not re.fullmatch(r"[\w./+@%,:=~ -]+", d) or d.startswith("-") or (
                "~" in d and (q or d.count("~") != 1 or not (d == "~" or d.startswith("~/")))):
            return cwd
        if not (d.startswith(("/", "./", "../", "~/")) or d in ("~", ".", "..")):
            return cwd  # bare relative DIR: bash may consult CDPATH (invisible here)
        c = os.path.join(cur, os.path.expanduser(d))
        cur, n = os.path.normpath(c), n + 1
        if os.path.realpath(c) != cur:
            return cwd  # symlink in the path (or `..` after one): logical and physical directories differ
    def opaque(w, s, t):  # a later segment whose command word could hide a cd (or run code the hook cannot see)
        f = re.match(r"\s*([A-Za-z0-9_./+-]+)(?:\s|$)", t)
        return bool(t.strip()) and (s != "&&" or not f or f.group(1) in SHELL_WORDS - SAFE_WORDS
                                    or os.path.basename(f.group(1)) in PREFIX_WORDS + SHELLS + ("timeout", "eval", "source", ".")
                                    or bool(unwrap(w)[1]))
    if not n or any(opaque(*x) for x in segs[n:]) or len(CD_WORD.findall(strip_heredocs(cmd))) != n:
        return cwd
    return cur


def aar_run_inner(w):
    """`aar run [--budget N] [--raw] -- CMD...` -> (CMD words, None, False); `aar run ... -c 'STR' [args]` -> ([], STR, opaque); anything else -> None.
    opaque = trailing args exist and STR uses $0..$9/$@/$*: the command is not visible, callers fail closed.
    The wrapper may also be `aar.py` or run through an interpreter (`python3 .../aar run`). It changes nothing about what the command may write."""
    if len(w) > 2 and re.fullmatch(r"python[\d.]*", os.path.basename(w[0])) and os.path.basename(w[1]) in ("aar", "aar.py", "runwrap.py"):
        w = w[1:]
    if w and os.path.basename(w[0]) == "runwrap.py":  # the runtime script itself behaves like `aar run`
        w = ["aar", "run"] + w[1:]
    if len(w) < 2 or os.path.basename(w[0]) not in ("aar", "aar.py") or w[1] != "run":
        return None
    i = 2
    while i < len(w):
        a = w[i]
        if a == "--":
            return w[i + 1:], None, False
        if a == "-c":
            return ([], w[i + 1], len(w) > i + 2 and bool(POSITIONAL.search(w[i + 1]))) if i + 1 < len(w) else None
        if a == "--budget":
            i += 1
        elif a != "--raw" and not a.startswith("--budget="):
            return (w[i:], None, False) if not a.startswith("-") else None
        i += 1
    return None


POSITIONAL = re.compile(r"\$[0-9@*]|\$\{[0-9@*]")  # `-c STR args`: STR sees the args as $0, $1, $@: the real command is not visible
_PFX_VAL = {"exec": ("-a",), "stdbuf": ("-i", "-o", "-e"), "ionice": ("-c", "-n", "-p", "-P", "-u"), "sudo": ("-u", "-g", "-h", "-p", "-C", "-D", "-R", "-T", "-U"), "env": ("-u", "-C", "-S"), "nice": ("-n",), "timeout": ("-s", "-k", "--signal", "--kill-after"), "xargs": ("-n", "-I", "-P", "-L", "-d", "-s")}
SHELLS = ("bash", "sh", "zsh", "dash")
UNWRAP_MAX = 5
NEST = "aar run (nesting too deep)"  # unwrap gave up: the real command is unknown, so the orchestrator is denied (fail closed)


def _strip_prefix(w):
    """Drop VAR=val words and prefix commands with their common options (sudo -u X, env -i -u X, nice -n N, time -p, timeout DUR)."""
    while w:
        v = os.path.basename(w[0])
        if "=" in w[0] and not w[0].startswith("-"):
            w = w[1:]
        elif v in PREFIX_WORDS or v == "timeout":
            vals, w = _PFX_VAL.get(v, ()), w[1:]
            while w and w[0].startswith("-") and w[0] != "--":
                w = w[2:] if w[0] in vals and len(w) > 1 else w[1:]
            if w and w[0] == "--":
                w = w[1:]
            if v == "timeout" and w and not w[0].startswith("-"):
                w = w[1:]  # DURATION
        else:
            break
    return w


def unwrap(w):
    """(words, -c strings, exhausted) after peeling `aar run` layers (and, inside one, `bash|sh -c STR`) plus prefix words/VAR=val
    between them. At most UNWRAP_MAX layers: if the command is still a wrapper after that, exhausted=True and callers fail CLOSED."""
    strs, wrapped = [], False
    for n in range(UNWRAP_MAX + 1):
        w = _strip_prefix(w)
        inner = aar_run_inner(w)
        if inner:
            wrapped = True
        elif wrapped and w and os.path.basename(w[0]) in SHELLS:
            i = next((k for k, x in enumerate(w[1:], 1) if re.fullmatch(r"-[A-Za-z]*c[A-Za-z]*", x)), None)
            inner = ([], w[i + 1], len(w) > i + 2 and bool(POSITIONAL.search(w[i + 1]))) if i is not None and i + 1 < len(w) else None
        if not inner:
            return w, strs, False
        if n == UNWRAP_MAX or inner[2]:
            return w, strs, True
        if inner[1] is not None:
            strs.append(inner[1])
        w = inner[0]
    return w, strs, False


def bash_targets(cmd):
    """(dest, strong, verb) of obvious write commands; dest None = unknown destination.
    strong = redirect/heredoc, tee, sed -i, perl -i (denied when dest is code); cp/mv/rm/patch stay advisory.
    Heredoc bodies and quoted strings are ignored.
    shortcut: regex/shlex heuristic; interpreter writes (`python - <<EOF`) are only flagged separately (INTERP_WRITE), never denied."""
    t = [(m.group(1).strip("'\""), True, "redirect") for m in REDIR.finditer(_mask(strip_heredocs(cmd))[0])]
    for w, _, _ in segments(cmd):
        w, strs, dead = unwrap(w)
        for x in strs:
            t += bash_targets(x)
        if dead:
            t.append((None, True, NEST))
        if not w:
            continue
        v, a = os.path.basename(w[0]), w[1:]
        rest = [x for x in a if not x.startswith("-") and not re.match(r"\d*>", x)]
        if v in ("sed", "perl") and any(SED_I.match(x) for x in a):
            t.append((rest[-1] if rest else None, True, v + "-i"))
        elif v in ("cp", "mv"):
            t.append((rest[-1] if rest else None, False, v))
        elif v in ("rm", "tee"):
            t += [(x, v == "tee", v) for x in rest] or ([(None, False, v)] if v == "rm" else [])
        elif v == "patch" or (v == "git" and rest[:1] == ["apply"]):
            t.append((None, False, v))
    return t


# ---- search coach (A1): pure decision functions, importable offline ----
GREP_CMDS = ("grep", "egrep", "fgrep")
SEARCH_CMDS = GREP_CMDS + ("rg", "ag", "ack", "find", "fd", "fdfind")
TEST_CMDS = ("pytest", "py.test", "jest", "vitest", "mocha", "tox", "phpunit")
CAT_MAX = 65536          # bytes: cat of a larger file is coached
READ_LINES_MAX = 1500    # Read without offset/limit
GREP_LINES_MAX = 200     # Grep content mode
BASH_SEARCH_BYTES = 16000  # ~4k tokens [ESTIMATE bytes/4]
GREP_LIMIT_LONG = ("--files-with-matches", "--files-without-match", "--count", "--max-count", "--quiet", "--silent")
COACH_MSG = {  # {q} = the concrete command (derived from the triggering call when safe, else QGEN[key]); {n} = cut lines
    "grep_r": "recursive grep prints every match: use {q} (budgeted, grouped by file, says what is omitted; `aar q files`/`aar q count` with the same pattern first if only locations or size matter).",
    "cat_big": "that file is over 64 KB: use {q} instead of cat.",
    "find_root": "scope the find: add -maxdepth or start from the project directory instead of / or ~; for names inside the project use {q}.",
    "pipe_head": "output was cut at {n} lines and the exit code of the left side is hidden: say the result is partial or set -o pipefail; better use {q}.",
    "read_big": "that Read returned over 1500 lines: read ranges (offset/limit) next time, e.g. {q}.",
    "grep_content": "content mode returned over 200 lines: use {q} (budgeted, with an omitted count), or output_mode count|files_with_matches first.",
    "bash_big": "that search output was large: use {q} (budgeted; `aar q count` with the same pattern first for the size).",
}
QGEN = {  # generic form of {q} when the command cannot be derived safely
    "grep_r": "`aar q grep PATTERN [PATH]`", "cat_big": "`aar q range FILE 1 120` (`aar q outline FILE` first for code)",
    "find_root": "`aar q files --glob '*.ext'`", "pipe_head": "`aar q grep PATTERN [PATH]` (searches) or `aar run -- CMD` (tests/builds)",
    "read_big": "`aar q outline FILE` then `aar q range FILE A B`", "grep_content": "`aar q grep PATTERN [PATH]`", "bash_big": "`aar q grep PATTERN [PATH]`",
}
_Q_LETTERS = {"i": "-i", "w": "-w", "F": "-F"}
_Q_HARMLESS = set("rRnHIEsT")  # grep options that do not change what the retrieval tool must do


def _glob_args(g):
    return ["--glob=" + g] if g.startswith("-") else ["--glob", g]


def _q_cmd(w, cwd=None):
    """`aar q grep ...` for a plain grep/egrep/fgrep/rg/git-grep word list, or None when any option or the pattern is not safely
    translatable (value-taking options, BRE operators that mean something else in the ERE `aar q` uses)."""
    v, a = os.path.basename(w[0]), list(w[1:])
    if v == "git":
        if a[:1] != ["grep"]:
            return None
        a = a[1:]
    elif v not in GREP_CMDS + ("rg",):
        return None
    rg = v == "rg"  # rg: many short options take a value or change semantics (-r replace, -E encoding, -s, -T, -I, -g): only i/w/F/n/H
    flags, pos, ere = (["-F"] if v == "fgrep" else []), [], v in ("egrep", "rg")
    for x in a:
        if x.startswith("--"):
            k, _, val = x.partition("=")
            if k in ("--line-number", "--with-filename") or (not rg and k in ("--recursive", "--no-messages", "--extended-regexp")):
                ere = ere or k == "--extended-regexp"
            elif k in ("--ignore-case", "--word-regexp", "--fixed-strings"):
                flags.append({"--ignore-case": "-i", "--word-regexp": "-w", "--fixed-strings": "-F"}[k])
            elif k == ("--glob" if rg else "--include") and val and not val.startswith("!"):
                flags += _glob_args(val)
            else:
                return None
        elif x.startswith("-") and len(x) > 1:
            for c in x[1:]:
                if c in _Q_LETTERS:
                    flags.append(_Q_LETTERS[c])
                elif c == "E" and not rg:
                    ere = True
                elif c not in (set("nH") if rg else _Q_HARMLESS):
                    return None
        else:
            pos.append(x)
    if not pos or "\n" in pos[0]:
        return None
    if v == "git" and pos[1:] and not (cwd and all(os.path.exists(resolve(x, cwd)) for x in pos[1:])):
        return None  # a git revision (`git grep foo HEAD`) or an unknown path: never derive a different search
    if not ere and "-F" not in flags and re.search(r"[|+?(){}]", pos[0]):
        return None  # BRE: these are literals/escapes there, operators in ERE
    flags = list(dict.fromkeys(flags))
    return _q_join(["aar", "q", "grep"] + flags + (["--"] if pos[0].startswith("-") else []) + [pos[0]] + [x for x in pos[1:] if x != "."])


def _q_join(w):
    import shlex  # lazy: only the coach needs it
    return "`" + " ".join(shlex.quote(x) for x in w) + "`"


def run_on():
    """`aar run` is opt-in (run.enabled): nothing steers to it unless the user turned it on."""
    return cv("run.enabled", False) is True


def _msg(key, q=None, n=0):
    g = QGEN[key] if run_on() else QGEN[key].replace(" or `aar run -- CMD` (tests/builds)", "")
    return COACH_MSG[key].replace("{n}", str(n)).replace("{q}", q or g)  # {q} last: a pattern may contain "{n}"


STRUCTURAL = ("grep_r", "grep_content", "bash_big")  # keys where ast-grep / LSP are worth mentioning


def _opt_letters(w, letters, stop="efmABCd"):
    """True if short-option cluster `w` (-rn, -nr) holds any of `letters`; stops at an option that takes a value."""
    if not re.fullmatch(r"-[A-Za-z0-9]+", w):
        return False
    for c in w[1:]:
        if c in letters:
            return True
        if c in stop:  # value-taking: the rest is its value
            return False
    return False


def _is_search_or_test(w):
    if not w:
        return False
    v = os.path.basename(w[0])
    sub = [x for x in w[1:] if not x.startswith("-")][:1]
    return (v in SEARCH_CMDS or v in TEST_CMDS or (v == "git" and sub == ["grep"])
            or (v in ("npm", "yarn", "pnpm", "cargo", "go", "make") and sub in (["test"], ["t"]))
            or (v == "ls" and any(x == "--recursive" or _opt_letters(x, "R", "") for x in w[1:]))
            or (v.startswith("python") and w[1:3] in (["-m", "pytest"], ["-m", "unittest"])))


def coach_pre(tool_name, tool_input, cwd=None):
    """[(pattern, message)] for a Bash command about to run. Never blocks; heredoc bodies and quoted text are ignored."""
    if tool_name != "Bash" or not isinstance(tool_input, dict) or not isinstance(tool_input.get("command"), str):
        return []
    cmd = tool_input["command"]
    segs = segments(cmd)
    hits, qs = [], {}
    for i, (w, sep, text) in enumerate(segs):
        if not w:
            continue
        v, a = os.path.basename(w[0]), w[1:]
        piped_on = i + 1 < len(segs) and segs[i + 1][1] == "|"
        if v in GREP_CMDS:
            rec = any(x in ("--recursive", "--dereference-recursive") or _opt_letters(x, "rR") for x in a)
            lim = any(x.split("=")[0] in GREP_LIMIT_LONG or _opt_letters(x, "lLcmq") for x in a)
            tail = []
            for j in range(i + 1, len(segs)):
                if segs[j][1] != "|":
                    break
                tail.append(os.path.basename(segs[j][0][0]) if segs[j][0] else "")
            if rec and not lim and not set(tail) & {"wc", "head", "tail"}:
                hits.append("grep_r")
                qs.setdefault("grep_r", _q_cmd(w, cwd))
        elif v == "cat" and not piped_on and ">" not in text.replace("2>", "") and sep != "|":
            for f in (x for x in a if not x.startswith("-")):
                try:
                    if os.path.getsize(resolve(f, cwd or "")) > CAT_MAX:
                        hits.append("cat_big")
                        qs.setdefault("cat_big", _q_join(["aar", "q", "range", f, "1", "120"]) + " (" + _q_join(["aar", "q", "outline", f]) + " first for code)")
                        break
                except OSError:
                    pass
        elif v == "find":
            paths = []
            for x in a:
                if x.startswith(("-", "(", "!")):
                    break
                paths.append(x)
            if any(x in ("/", "~", "~/", "$HOME", "$HOME/") for x in paths) and "-maxdepth" not in a:
                hits.append("find_root")
                nm = [a[j + 1] for j in range(len(a) - 1) if a[j] in ("-name", "-iname")]
                if len(nm) == 1:
                    qs.setdefault("find_root", _q_join(["aar", "q", "files"] + _glob_args(nm[0])))
    return [(k, _msg(k, qs.get(k))) for k in dict.fromkeys(hits)]


def _resp_text(resp):
    if isinstance(resp, str):
        return resp
    if isinstance(resp, dict):
        for k in ("stdout", "content"):
            if isinstance(resp.get(k), str):
                return resp[k]
        f = resp.get("file")
        if isinstance(f, dict) and isinstance(f.get("content"), str):
            return f["content"]
        return "\n".join(strings(resp))
    return "" if resp is None else json.dumps(resp, ensure_ascii=False, default=str)


def _lines(resp, *keys):
    """Line count of a tool response: an explicit counter field when present, else newlines of its text."""
    for src in (resp, resp.get("file") if isinstance(resp, dict) else None):
        if isinstance(src, dict):
            for k in keys:
                if isinstance(src.get(k), int) and not isinstance(src.get(k), bool):
                    return src[k]
    t = _resp_text(resp)
    return t.count("\n") + (1 if t and not t.endswith("\n") else 0)


def _cut_lines(cmd, resp):
    """(N, words of the left search/test stage) if the last pipeline stage is `head -n N`/`head -N`/`tail -n N`, the left side is a
    search/list/test command, there is no pipefail and stdout has exactly N lines (truncation likely); else (0, None)."""
    if "pipefail" in cmd:
        return 0, None
    segs = segments(cmd)
    if len(segs) < 2 or segs[-1][1] != "|" or not segs[-1][0] or os.path.basename(segs[-1][0][0]) not in ("head", "tail"):
        return 0, None
    a = segs[-1][0][1:]
    m = re.fullmatch(r"-n(\d+)|-(\d+)", a[0]) if len(a) == 1 else None
    n = int(m.group(1) or m.group(2)) if m else int(a[1]) if len(a) == 2 and a[0] == "-n" and a[1].isdigit() else 0
    j, left = len(segs) - 1, None
    while n and j > 0 and segs[j][1] == "|":  # only the pipeline that ends in head/tail
        j -= 1
        left = left or (segs[j][0] if _is_search_or_test(segs[j][0]) else None)
    if n < 1 or not left:
        return 0, None
    t = _resp_text(resp)
    return (n, left) if len(t.splitlines()) == n else (0, None)


def coach_post(tool_name, tool_input, tool_response):
    """[(pattern, message)] for a finished tool call whose output was larger than a coached budget."""
    ti = tool_input if isinstance(tool_input, dict) else {}
    if tool_name == "Read" and ti.get("offset") is None and ti.get("limit") is None:
        if _lines(tool_response, "numLines", "totalLines") > READ_LINES_MAX:
            f = ti.get("file_path")
            q = _q_join(["aar", "q", "outline", f]) + " then " + _q_join(["aar", "q", "range", f, "A", "B"]) if isinstance(f, str) and f else None
            return [("read_big", _msg("read_big", q))]
    elif tool_name == "Grep" and ti.get("output_mode") == "content":
        if _lines(tool_response, "numLines") > GREP_LINES_MAX:
            p, q = ti.get("pattern"), None
            if isinstance(p, str) and p and not ti.get("multiline"):  # same ripgrep-style regex; only the plain options are carried over
                q = _q_join(["aar", "q", "grep"] + (["-i"] if ti.get("-i") else []) + (_glob_args(ti["glob"]) if isinstance(ti.get("glob"), str) else [])
                            + (["--"] if p.startswith("-") else []) + [p] + ([ti["path"]] if isinstance(ti.get("path"), str) else []))
            return [("grep_content", _msg("grep_content", q))]
    elif tool_name == "Bash" and isinstance(ti.get("command"), str):
        n, left = _cut_lines(ti["command"], tool_response)
        if n:
            v = os.path.basename(left[0])
            q = _q_cmd(left) if v in GREP_CMDS + ("rg", "git") else None
            if v not in SEARCH_CMDS + ("git", "ls") and run_on():  # tests/builds: the wrapper keeps errors and the exit code
                q = _q_join(["aar", "run", "--"] + left)
            return [("pipe_head", _msg("pipe_head", q, n))]
        found = [w for w, _, _ in segments(ti["command"]) if _is_search_or_test(w) and os.path.basename(w[0]) in SEARCH_CMDS + ("git",)]
        if found and len(_resp_text(tool_response).encode()) > BASH_SEARCH_BYTES:
            return [("bash_big", _msg("bash_big", _q_cmd(found[0])))]
    return []


def _tool_version(name):
    import subprocess
    try:
        r = subprocess.run([name, "--version"], capture_output=True, text=True, timeout=2)
        return "ast-grep" in (r.stdout + r.stderr).lower()
    except (OSError, subprocess.SubprocessError):
        return False


def coach(ev, d, st):
    """Hook wiring: at most one note per pattern per session (state.json `coach`); never blocks."""
    if cv("search_coach.mode", "advisory") != "advisory":
        return
    tn, ti = d.get("tool_name") or "", d.get("tool_input")
    if tn == "LSP":
        st["coach_lsp"] = 1
    hits = (coach_pre(tn, ti, d.get("cwd")) if ev == "PreToolUse"
            else coach_post(tn, ti, d.get("tool_response")) if ev == "PostToolUse" else [])
    seen = st.get("coach") or {}
    hits = [(k, m) for k, m in hits if k not in seen]
    if not hits:
        return
    st.setdefault("coach", {}).update(dict.fromkeys((k for k, _ in hits), 1))
    tools = st.get("coach_tools")
    if tools is None and any(k in STRUCTURAL for k, _ in hits):
        tools = st["coach_tools"] = {"ast_grep": any(_tool_version(n) for n in ("ast-grep", "sg"))}
    bump = getattr(A, "eff_bump", None)  # efficiency counters (1.2); absent in older aarlib
    for k, m in hits:
        if bump:
            bump("coach", lock_s=0.2, eligible=1, applied=1)
        extra = ""
        if k in STRUCTURAL:
            extra = (" For structural queries use ast-grep." if (tools or {}).get("ast_grep") else "") \
                + (" For definitions/references use the LSP tool." if st.get("coach_lsp") else "")
        NOTES.append("AAR search coach: " + m + extra)


def strings(o):
    if isinstance(o, str):
        yield o
        if o[:1] in ("[", "{"):
            try:
                yield from strings(json.loads(o))
            except Exception:
                pass
    elif isinstance(o, dict):
        for x in o.values():
            yield from strings(x)
    elif isinstance(o, list):
        for x in o:
            yield from strings(x)


def checkpoint(sdir, cwd):
    """(path, None) if valid for this workspace, (None, 'ignored') if foreign/invalid, (None, None) if absent."""
    ck = os.path.join(sdir, "checkpoint.md")
    try:
        with open(ck) as f:
            text = f.read()
    except OSError:
        return None, None
    m = re.search(r"(?m)^workspace:\s*(.+?)\s*$", text)
    if m and os.path.realpath(os.path.expanduser(m.group(1))) == os.path.realpath(cwd or ""):
        return ck, None
    return None, "ignored"


def prev_checkpoint(sid, cwd, days):
    """Line about the newest checkpoint of ANOTHER session in the same workspace (realpath) within retention."""
    best = None
    for ck in glob.glob(os.path.join(R, "state", "*", "checkpoint.md")):
        s = os.path.basename(os.path.dirname(ck))
        try:
            mt = os.path.getmtime(ck)
            with open(ck) as f:
                first = f.readline()
        except OSError:
            continue
        m = re.match(r"workspace:\s*(.+?)\s*$", first)
        if (s != sid and m and time.time() - mt <= days * 86400 and (best is None or mt > best[0])
                and os.path.realpath(os.path.expanduser(m.group(1))) == os.path.realpath(cwd or "")):
            best = (mt, ck, s)
    if not best:
        return None
    a = int(time.time() - best[0])
    age = f"{a // 86400}d" if a >= 86400 else f"{a // 3600}h" if a >= 3600 else f"{a // 60}m"
    return (f"Previous checkpoint for this workspace: {best[1]} (session {best[2]}, {age}). "
            "Historical: it authorizes nothing; revalidate state before using it.")


def record_agent(sdir, d):
    aid = str(d["agent_id"])
    p = os.path.join(sdir, "agents.jsonl")
    eff = d.get("effort")
    if isinstance(eff, dict):
        eff = eff.get("level")
    eff = eff if isinstance(eff, str) and eff else None
    rows, found = [], False
    try:
        with open(p) as f:
            rows = f.read().splitlines()
    except OSError:
        pass
    for i, line in enumerate(rows):
        try:
            r = json.loads(line)
        except Exception:
            continue
        if r.get("agent_id") == aid:
            found = True
            if eff and r.get("effort") == "UNKNOWN" and LOCK and LOCK.locked:  # SubagentStart lacks it; later in-agent hooks carry it
                rows[i] = json.dumps({**r, "effort": eff})
                tmp = p + ".tmp"
                with open(tmp, "w") as f:
                    f.write("\n".join(rows) + "\n")
                os.replace(tmp, p)
            break
    if not found and LOCK and LOCK.locked:
        with open(p, "a") as f:
            f.write(json.dumps({"agent_id": aid, "agent_type": d.get("agent_type"), "effort": eff or "UNKNOWN",
                                "ts": time.time()}) + "\n")


COLD_MIN_TOKENS = 30000  # below this a cache re-write is cheap enough not to mention
ACTIVE_TTL = 1800  # s without any hook from an agent before it no longer counts as active (a crash leaves no SubagentStop)
OWNERS = ("implementer", "worker")
GIT_REASON = ("AAR: another owner is working in this worktree; this git command can discard or capture their changes. "
              "Use git diff/git show, a separate `git worktree add`, or commit only your own paths.")


def touch_active(st, d):
    """SubagentStart / any in-agent hook marks the aar:* agent active; SubagentStop clears it."""
    aid, ty = str(d.get("agent_id") or ""), str(d.get("agent_type") or "")
    if not aid or not ty.startswith("aar:"):
        return
    act = st.get("active")
    if d.get("hook_event_name") == "SubagentStop":
        if act:
            act.pop(aid, None)
        return
    now = time.time()
    cwd = os.path.realpath(d["cwd"]) if d.get("cwd") else ""
    if not act or aid not in act or now - act[aid][1] > 60 or (cwd and len(act[aid]) < 3):  # one state write per minute per agent at most
        act = st.setdefault("active", {})
        act[aid] = [ty, now, cwd]
        for k in list(act)[:-50]:
            del act[k]


def _git_dir(cmd, cur):
    """(directory, found): where the first git command in `cmd` acts, looking through aar run / prefixes / shell -c strings."""
    for w, _, _ in segments(cmd):
        w, strs, _ = unwrap(w)
        for x in strs:
            cur, found = _git_dir(x, cur)
            if found:
                return cur, True
        if w and w[0] == "cd" and len(w) > 1:
            cur = resolve(w[1], cur)
        elif w and os.path.basename(w[0]) == "git":
            a, i = w[1:], 0
            while i < len(a) and a[i].startswith("-"):  # global options
                if a[i] == "-C" and i + 1 < len(a):
                    return resolve(a[i + 1], cur), True
                i += 2 if a[i] in ("-C", "-c", "--git-dir", "--work-tree", "--namespace") else 1
            return cur, True
    return cur, False


def git_target(cmd, cwd):
    """Directory the git command acts on: `-C <dir>`, else a leading `cd <dir>`, else cwd (realpath)."""
    return os.path.realpath(_git_dir(cmd, cwd or "")[0])


def other_owners(st, aid, target=None):
    """Active owners other than `aid`; with `target`, only those whose recorded cwd is in the same worktree.
    shortcut: same worktree = one cwd is a realpath prefix of the other (no `git rev-parse` per hook); records without cwd count as same."""
    now = time.time()
    same = lambda c: not target or not c or c == target or c.startswith(target + os.sep) or target.startswith(c + os.sep)
    return [k for k, v in (st.get("active") or {}).items()
            if k != aid and v[0].split(":")[-1] in OWNERS and now - v[1] < ACTIVE_TTL and same(v[2] if len(v) > 2 else "")]


def git_risky(cmd):
    """Name of the first git command in `cmd` that can discard or capture another owner's worktree changes, else None."""
    for w, _, _ in segments(cmd):
        w, strs, dead = unwrap(w)
        if dead:
            return NEST
        for x in strs:
            if git_risky(x):
                return git_risky(x)
        if not w or os.path.basename(w[0]) != "git":
            continue
        a, i = w[1:], 0
        while i < len(a) and a[i].startswith("-"):  # global options
            i += 2 if a[i] in ("-C", "-c", "--git-dir", "--work-tree", "--namespace") else 1
        if i >= len(a):
            continue
        sub, args = a[i], a[i + 1:]
        pos = [x for x in args if not x.startswith("-")]
        if sub == "stash" and (pos[:1] or ["push"])[0] not in ("list", "show"):
            return "git stash"
        if sub == "reset" and "--hard" in args:
            return "git reset --hard"
        if sub == "checkout" and ("--" in args or "." in args):
            return "git checkout"
        if sub == "restore" and not (any(x == "--staged" or _opt_letters(x, "S", "s") for x in args)
                                     and not any(x in ("--worktree", "-W") for x in args)):
            return "git restore"
        if (sub == "clean" and any(x == "--force" or _opt_letters(x, "f", "e") for x in args)
                and not any(x == "--dry-run" or _opt_letters(x, "n", "e") for x in args)):
            return "git clean"
        if sub == "commit" and any(x == "--all" or _opt_letters(x, "a", "mFCcS") for x in args):
            return "git commit -a"
    return None


def agent_type(sdir, aid):
    try:
        with open(os.path.join(sdir, "agents.jsonl")) as f:
            for line in f:
                try:
                    r = json.loads(line)
                except Exception:
                    continue
                if r.get("agent_id") == aid:
                    return str(r.get("agent_type") or "")
    except OSError:
        pass
    return ""


def cv(path, default):
    """Config value by dotted path with a hard-coded fallback (a broken defaults file must not disable the hook)."""
    cur = CFG
    for k in path.split("."):
        if not isinstance(cur, dict) or k not in cur:
            return default
        cur = cur[k]
    return cur


def sha(x):
    return hashlib.sha256(x.encode()).hexdigest()


def has_sentinel(st, text):
    """True if `text` holds an AAR-T id whose hash is the current (or the previous, right after a rotation) one."""
    sn = st.get("sentinel") or {}
    hs = {sn.get("h"), *(sn.get("prev") or [])} - {None}
    return any(sha(m) in hs for m in SENT_RE.findall(text or ""))


def new_sentinel(st, sdir):
    """Synthetic task id; only its hash (plus task.json constraints, if any) is kept."""
    tid = "AAR-T-" + os.urandom(3).hex()
    cons = load(os.path.join(sdir, "task.json"), {}).get("constraints")
    cons = [str(c)[:200] for c in cons if isinstance(c, (str, int, float))][:20] if isinstance(cons, list) else []
    old = (st.get("sentinel") or {}).get("h")
    st["sentinel"] = {"h": sha(tid), "prev": [old] if old else [], "constraints": cons, "ts": time.time()}
    return tid


PROFILES = {  # EXPERIMENTAL routing profiles; balanced = the text in policy.md, left untouched
    "economy": "scout Haiku low · worker Haiku low · researcher Haiku low · implementer Sonnet low (medium for bugfix/refactor) · "
               "reviewer Sonnet medium · auditor Opus medium",
    "precision": "scout Haiku medium · worker Haiku medium · researcher Sonnet medium · implementer Sonnet high · "
                 "reviewer Sonnet high · auditor Opus high",
}


def render_models(text, profile):
    """policy text with its `Models (...)` line rendered for `profile` (balanced/unknown: unchanged)."""
    if profile not in PROFILES:
        return text
    return re.sub(r"(?m)^Models \(.*?\): .*?\. Escalate", lambda m: f"Models (profile {profile}; pass `model` and `effort` explicitly in the Agent call): "
                  f"{PROFILES[profile]}. Escalate", text, count=1)


def mode_block(role):
    """Style block for a role (orchestrator or aar:<role> base name) from config communication.modes; '' for normal.
    Unknown/unreadable mode falls back to compact."""
    mode = cv("communication.modes." + role, "compact")
    mode = mode if mode in MODES else "compact"
    if mode == "normal":
        return ""
    path = (os.path.join(PLUGIN_ROOT, "third_party", "caveman", "SKILL.md") if mode == "caveman"
            else os.path.join(HERE, "modes", mode + ".md"))
    try:
        with open(path, encoding="utf-8") as f:
            body = f.read()
        if mode == "caveman" and body.startswith("---"):
            body = body.split("---", 2)[-1]
        with open(os.path.join(HERE, "modes", "preserve.md"), encoding="utf-8") as f:
            return f"Response mode: {mode}\n{body.strip()}\n{f.read().strip()}"
    except OSError:  # broken install: a minimal compact contract instead of silence
        return "Response mode: compact\nShort report, no introduction or closing; contract fields only."


def handoff_message(path, offset):
    """Report text the subagent returned after `offset` bytes of its transcript: input.message of the last
    SubagentHandback tool_use, else None."""
    msg = None
    try:
        with open(path, "rb") as f:
            f.seek(offset)
            raw = f.read(4_000_000)
    except OSError:
        return None
    for line in raw.splitlines():
        if b"SubagentHandback" not in line:
            continue
        try:
            c = (json.loads(line).get("message") or {}).get("content")
        except ValueError:
            continue
        for b in c if isinstance(c, list) else ():
            if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("name") == "SubagentHandback":
                m = (b.get("input") or {}).get("message")
                msg = m if isinstance(m, str) else msg
    return msg


def report_from(st, d, aid):
    """The subagent's real report from a SubagentStop input, or None if this transcript offset was already judged."""
    tp = d.get("agent_transcript_path")
    last = d.get("last_assistant_message")
    last = last if isinstance(last, str) else ""
    if isinstance(tp, str) and tp:
        try:
            size = os.path.getsize(tp)
        except OSError:
            return last
        reps = st.setdefault("reports", {})
        prev = reps.get(aid, 0)
        if size <= prev:
            return None
        reps[aid] = size
        m = handoff_message(tp, prev)
        return last if m is None else m
    return last


def last_context(path, ttl=None):
    """Tokens in the context of the agent's last request (input + cache), from the tail of its transcript.
    ttl, if a list, receives the cache TTL in seconds of that request (3600 if 1h caching was requested/used, else 300)."""
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 300_000))
            tail = f.read().splitlines()
    except OSError:
        return None
    for line in reversed(tail):
        try:
            u = (json.loads(line).get("message") or {}).get("usage")
        except ValueError:
            continue
        if isinstance(u, dict):
            if isinstance(ttl, list):
                o = json.loads(line)
                cc = u.get("cache_creation") if isinstance(u.get("cache_creation"), dict) else {}
                ttl.append(3600 if o.get("promptCacheRequested") == "1h" or (cc.get("ephemeral_1h_input_tokens") or 0) > 0 else 300)
            return sum(int(u.get(k) or 0) for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
    return None


def resp_json(resp):
    """First JSON object with a 'success' key inside a tool_response (str, dict or content list), else None."""
    if isinstance(resp, dict) and "success" in resp:
        return resp
    for t in strings(resp):
        if t[:1] == "{":
            try:
                v = json.loads(t)
            except ValueError:
                continue
            if isinstance(v, dict) and "success" in v:
                return v
    return None


def handoff(st, cn, ty, text, aid=""):
    """Judge a subagent report. ty may carry a plugin prefix ('aar:reviewer'); only known base types are judged."""
    base = ty.split(":")[-1]
    if base in HANDED:
        st["handed_off"] = 1
    if base in HANDOFF_TYPES:
        head = "\n".join((text or "").split("\n")[:15])
        ms = list(HANDOFF_RE.finditer(text or "")) or list(HANDOFF_MD.finditer(head)) or list(HANDOFF_SAL.finditer(head))
        status = ms[-1].group(1).upper() if ms else "NONE"
        if not ms:
            mv = list(HANDOFF_VERDICT.finditer(head))
            if mv:
                ms, status = mv, VERDICT_MAP[re.sub(r"\s+", " ", mv[-1].group(1).upper())]
        if aid:
            ag = st.setdefault("agent_status", {})
            ag[aid] = status
            for k in list(ag)[:-200]:
                del ag[k]
        fmt = False
        if not ms:  # one unambiguous inline status in the first 15 lines = FORMAT (never PASS); conflicting/none = FAIL
            vals = {m.group(1).upper() for m in HANDOFF_INLINE.finditer(head)}
            if len(vals) == 1:
                status, fmt = vals.pop(), True
                if aid:
                    st["agent_status"][aid] = status
        if fmt:
            st["handoff_fails"] = 0  # the agent did report a status: not a lost report
            st["protocol_fails"] = st.get("protocol_fails", 0) + 1
            EV["protocol_format"] = EV.get("protocol_format", 0) + 1
            setc(cn, "handoff", "FORMAT", f"{ty} status inline, not on its own line (format)")
        elif ms:
            st["handoff_fails"] = 0
            setc(cn, "handoff", "PASS", ty + (" PARTIAL" if status == "PARTIAL" else ""))
            if status == "PARTIAL":
                EV["partial_handoffs"] = EV.get("partial_handoffs", 0) + 1
        else:
            st["handoff_fails"] = st.get("handoff_fails", 0) + 1  # statusline: >=2 in a row = context signal
            setc(cn, "handoff", "FAIL", f"{ty} without status: line")


def bump(st, name, main=True):
    """Count a main-thread enforcement/policy event; post-handoff ones also count apart (heuristic)."""
    EV[name] = EV.get(name, 0) + 1
    if main and st.get("handed_off") and name != "post_handoff_edits":
        EV["post_handoff_edits"] = EV.get("post_handoff_edits", 0) + 1


def deny_edit(st, cn, sdir, detail, instr=False):
    st["edit_blocks"] = st.get("edit_blocks", 0) + 1
    bump(st, "enforcement_blocks")
    kind = "instr" if instr else "bash" if detail.startswith("bash ") else "edit"
    seen = st.setdefault("denied", [])
    if kind in seen:  # same blocked attempt repeated in the turn after receiving the deny: feedback ignored
        st["viol"] = st.get("viol", 0) + 1
        setc(cn, "instruction", "FAIL", f"deny repetido ({kind}) {detail[:150]}")
    else:
        seen.append(kind)
        if EV.get("policy_violations", 0) < VIOL_FAIL:  # never mask drift already established by violations
            setc(cn, "instruction", "PASS", "enforced")
    DENIED.append(1)
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "permissionDecision": "deny",
        "permissionDecisionReason": (
        "AAR: this is a global instruction (skills|agents in the Claude Code config dir); it is only enabled with a session override that the user "
        f"must run themselves (`! {CLI} allow-edit {os.path.basename(sdir)} --ttl MIN`), for a task explicitly "
        "authorized by the user.") if instr else "AAR: the orchestrator does not edit code. Delegate to implementer/worker. "
        "If the user explicitly asked you to edit directly, ask them to run "
        f"`! {CLI} allow-edit {os.path.basename(sdir)}` themselves."}}))


def violation(st, cn, detail, main=True):
    """Heuristic policy violation (advisory/self-override/subagent global write); FAIL only from VIOL_FAIL per session."""
    bump(st, "policy_violations", main)
    n = EV["policy_violations"]
    setc(cn, "instruction", "FAIL" if n >= VIOL_FAIL else "PASS", detail if n < VIOL_FAIL else f"{n} policy_violations: {detail[:150]}")


def advisory(st, cn, sdir, detail):
    """Non-blocking: counts a policy_violation, one additionalContext per turn."""
    violation(st, cn, detail)
    if not st.get("adv"):
        st["adv"] = 1
        out("PreToolUse", f"AAR (advisory, non-blocking): possible bypass of the edit block ({detail[:80]}). "
                          "The orchestrator does not edit code: delegate to implementer/worker.")


def brief_checks(tn, ti, d, st, cn, sdir):
    """Main-thread Agent/SendMessage: pending handoff, task id in the brief (recall, FAIL is only recorded) and the
    reuse guard (advisory) for SendMessage."""
    ty = str(ti.get("subagent_type") or "")
    if tn == "SendMessage":
        tid, label = str(ti.get("to") or ""), "SendMessage"
    elif ty.startswith("aar:"):
        st.setdefault("pending", []).append(st.get("turns", 0))
        tid, label = "", ty
    else:
        return
    if cv("recall.enabled", True) and st.get("sentinel"):
        if has_sentinel(st, "\n".join(strings(ti))):
            setc(cn, "recall", "PASS", f"brief with task id ({label})")
        else:
            setc(cn, "recall", "FAIL", f"brief without task id ({label})")
    tp = d.get("transcript_path")
    if tn == "SendMessage" and re.fullmatch(r"[\w-]{1,64}", tid) and isinstance(tp, str) and tp:
        root = os.path.splitext(tp)[0]
        path = next((p for p in (f"{root}/subagents/agent-{tid}.jsonl",
                                 f"{os.path.dirname(tp)}/subagents/agent-{tid}.jsonl") if os.path.isfile(p)), None)
        if not path:
            out("PreToolUse", f"AAR (advisory): agent '{tid[:40]}' not found (nonexistent or referenced by name; "
                              "use the agent id). Prefer a new agent with a compact brief.")
            return
        tl = []
        ctx, last = last_context(path, tl), (st.get("agent_status") or {}).get(tid)
        lim = cv("reuse.max_context_tokens", 120000)
        try:
            idle = time.time() - os.path.getmtime(path)
        except OSError:
            idle = 0
        if cv("reuse.cold_advisory", True) and ctx is not None and tl and ctx >= COLD_MIN_TOKENS and idle > tl[0]:
            out("PreToolUse", f"AAR (advisory): cache for this agent has likely expired ({int(idle // 60)} min idle > TTL {tl[0] // 60} min): "
                              f"resuming re-writes ~{ctx} tokens [ESTIMATE]. Resume if continuity matters; otherwise a fresh agent "
                              "with a compact brief may cost less.")
        if (ctx is not None and ctx > lim) or last == "BLOCKED":
            why = f"context {ctx} tok > {lim}" if ctx is not None and ctx > lim else "its last status was BLOCKED"
            out("PreToolUse", f"AAR (advisory): reusing this agent is risky ({why}); prefer a new agent with a compact brief.")


DENIED = []     # set when a deny decision was printed: nothing else is emitted for that invocation
NOTES = []      # additionalContext lines for the current invocation (printed once by emit)
UPD = {}        # PostToolUse updatedToolOutput (output filter)
SIGS_MAX = 200  # bounded memory per agent
ERR_LINE = re.compile(r"error|warn|fail|exception|traceback|panic|fatal|denied|not found|assert|[^\s:]+:\d+", re.I)


def emit(ev):
    if DENIED:
        return
    if NOTES or UPD:
        o = {"hookEventName": ev}
        if NOTES:
            o["additionalContext"] = "\n".join(NOTES)
        if UPD:
            o["updatedToolOutput"] = UPD["v"]
        print(json.dumps({"hookSpecificOutput": o}))


def _trim(dct):
    while len(dct) > SIGS_MAX:
        del dct[next(iter(dct))]


def loop_state(sdir):
    """loop.json, reset when its shape is not the expected one."""
    L = get(sdir, "loop.json", {})
    ok = isinstance(L.get("_epoch", 0), int)
    for k, v in L.items():
        if k != "_epoch" and not (isinstance(v, dict) and isinstance(v.get("sigs"), dict) and isinstance(v.get("reads"), dict)
                                  and all(isinstance(e, list) and len(e) == 4 for e in list(v["sigs"].values()) + list(v["reads"].values()))):
            ok = False
    if not ok:
        L.clear()
    return L


LOOP_TOOLS = ("Read", "Grep", "Glob", "Bash", "WebFetch", "WebSearch")  # plus mcp__*: the tools the guard handles


def loop_handles(ev, tn):
    """False = the hook must not even load loop.json for this event/tool."""
    if ev == "PreToolUse":
        return tn in EDIT_TOOLS
    return ev == "PostCompact" or tn in LOOP_TOOLS or tn.startswith("mcp__")


def edit_epoch_bump(L, tn, ti):
    """Edit tools, or a Bash command with a write target other than /dev/*, start a new epoch: earlier streaks no longer count."""
    if tn in EDIT_TOOLS or (tn == "Bash" and isinstance((ti or {}).get("command"), str)
                            and any(x is None or not x.startswith("/dev/") for x, _, _ in bash_targets(ti["command"]))):
        L["_epoch"] = L.get("_epoch", 0) + 1
        return True
    return False


def loop_compact(L):
    for v in L.values():
        if isinstance(v, dict):
            v["reads"] = {}


def loop_step(L, ak, tn, ti, tr, cwd="", mode="advisory", threshold=3, error=None, statf=None):
    """Record one finished tool call of agent key `ak` in loop state L; returns [(kind, text)] with kind in
    loop_repeat | loop_advisory | dup_read | dup_read_advisory (the advisory ones carry the text to show).
    error != None = a failed call (its text stands for the result); statf(path) -> [mtime_ns, size] overrides os.stat."""
    res = []
    ti = ti if isinstance(ti, dict) else {}
    a = L.setdefault(ak, {"sigs": {}, "reads": {}})
    for k in [k for k in L if k not in ("_epoch", "main", ak)][:-19]:  # at most 20 agents; SubagentStop only fires for aar:*
        del L[k]
    if tn in ("Agent", "Task", "SendMessage"):  # repeats are reuse, handled elsewhere
        return res
    ep = L.get("_epoch", 0)
    inp = json.dumps({k: v for k, v in ti.items() if k != "description"}, sort_keys=True, ensure_ascii=False, default=str)  # description is free text the model rewrites per call
    if isinstance(tr, dict):  # volatile timing fields must not make identical results look different
        tr = {k: v for k, v in tr.items() if k not in ("durationMs", "durationSeconds", "duration_ms")
              and not (k.endswith("Ms") and isinstance(v, (int, float)) and not isinstance(v, bool))}
    r = str(error) if error is not None else json.dumps(tr, sort_keys=True, ensure_ascii=False, default=str)
    sg, rh = sha(tn + "\0" + inp)[:16], sha(r)[:16]
    prev = a["sigs"].pop(sg, None)
    e = [rh, ep, prev[2] + 1, prev[3]] if prev and prev[0] == rh and prev[1] == ep else [rh, ep, 1, prev[3] if prev else 0]
    a["sigs"][sg] = e
    _trim(a["sigs"])
    if e[2] >= threshold:
        res.append(("loop_repeat", ""))
        if mode == "advisory" and not e[3]:
            e[3] = 1
            res.append(("loop_advisory", f"AAR loop guard: {tn} {inp[:80]} returned the same result {e[2]} times with no edits in between. "
                        "Do not repeat it unchanged: read the error, change the hypothesis, or escalate. If you are deliberately polling, ignore this."))
    fp = ti.get("file_path")
    if error is None and tn == "Read" and isinstance(fp, str):
        try:
            rp = resolve(fp, cwd)
            sx = statf(rp) if statf else os.stat(rp)
            fs = list(sx) if statf else [sx.st_mtime_ns, sx.st_size]
        except OSError:
            return res
        key = f"{rp}|{ti.get('offset')}|{ti.get('limit')}"
        r = a["reads"].pop(key, None)
        if r and r[:2] == fs:
            r[2] += 1
            res.append(("dup_read", ""))
            if r[2] >= 2 and not r[3] and mode == "advisory":
                r[3] = 1
                res.append(("dup_read_advisory", f"AAR: {rp} was already read unchanged with the same range {r[2]} times since the last "
                            "compaction; it may already be in context. Re-read only if it was cleared or you need a different range."))
        else:
            r = fs + [0, 0]
        a["reads"][key] = r
        _trim(a["reads"])
    return res


def loop_guard(ev, d, sdir, cwd):
    """H1: repeated identical tool call with the same result and no edit in between; duplicate unchanged Reads. Never blocks."""
    mode = cv("loop_guard.mode", "advisory")
    tn, ti = d.get("tool_name") or "", d.get("tool_input")
    if mode not in ("record", "advisory") or not loop_handles(ev, tn):
        return
    L = loop_state(sdir)
    if ev == "PreToolUse":
        edit_epoch_bump(L, tn, ti)
        return
    if ev == "PostCompact":
        loop_compact(L)
        return
    if tn == "Bash":
        edit_epoch_bump(L, tn, ti)
    err = str(d.get("error")) if ev == "PostToolUseFailure" else None
    counter = {"loop_repeat": "loop_repeats", "dup_read": "dup_reads", "loop_advisory": "loop_advisories"}
    for kind, text in loop_step(L, str(d.get("agent_id") or "main"), tn, ti, d.get("tool_response"), cwd, mode,
                                cv("loop_guard.threshold", 3), error=err):
        if kind in counter:
            EV[counter[kind]] = EV.get(counter[kind], 0) + 1
        if text:
            NOTES.append(text)


def _filter(d):
    try:
        r = output_filter(d, str(d.get("session_id")))
        if r is not None:
            UPD["v"] = r
    except Exception:
        pass


def raw_purge(days):
    A.raw_purge(days, os.path.join(R, "raw"))


def save_raw(path, text):
    """Raw store lives in aarlib (shared with `aar run`); limits come from output_filter.* of the hook's config."""
    return A.save_raw(path, text, cv("output_filter.raw_max_mb", 50), cv("output_filter.raw_retention_days", 3))


def lossy(text, head, tail):
    """(filtered text without footer, kept line count, total) keeping head/tail, error-like lines +-1 and collapsing repeats."""
    ls = text.splitlines()
    n = len(ls)
    if n <= head + tail:
        return None
    keep = set(range(head)) | set(range(n - tail, n))
    for i in range(head, n - tail):
        if ERR_LINE.search(ls[i][:2000]):  # long lines: scan the start only (regex cost)
            keep.update((i - 1, i, i + 1))
    ks = sorted(keep)
    outl, last, i = [], -1, 0
    while i < len(ks):
        k = ks[i]
        if k - last > 1:
            outl.append(f"[AAR: … {k - last - 1} lines elided …]")
        j = i
        while j + 1 < len(ks) and ks[j + 1] == ks[j] + 1 and ls[ks[j + 1]] == ls[k]:
            j += 1
        outl.append(ls[k] + (f"  [x{j - i + 1}]" if j > i else ""))
        last, i = ks[j], j + 1
    return "\n".join(outl), len(ks), n


def minified(so):
    """Minified JSON text only if exact and smaller (see serialize.minified)."""
    import serialize
    return serialize.minified(so)


def output_filter(d, sid):
    """H2 (experimental, off by default): returns the new tool_response or None (keep the original)."""
    resp = d.get("tool_response")
    if not cv("output_filter.enabled", False) or d.get("tool_name") != "Bash" or not isinstance(resp, dict):
        return None
    so = resp.get("stdout")
    if not isinstance(so, str):
        return None
    old = len(so.encode())
    if old <= cv("output_filter.min_bytes", 16000):
        return None
    path = os.path.join(R, "raw", sid, sha(so)[:12] + ".txt")
    A.eff_bump("output_filter", lock_s=0.2, eligible=1)
    import serialize
    fmt, new, _ = serialize.select(so, min_rows=cv("serialization.toon_min_rows", 6), toon=cv("serialization.toon", True))
    if fmt == "raw":
        r = lossy(so, cv("output_filter.head_lines", 40), cv("output_filter.tail_lines", 60))
        if not r:
            A.eff_bump("output_filter", lock_s=0.2, fallback=1)
            return None
        body, kept, total = r
        new = f"{body}\n[AAR output filter: kept {kept} of {total} lines; full stdout saved at {path} — Read it if anything is missing]"
        lossless = False
    else:
        lossless = True
    if len(new.encode()) > old * 0.8:
        A.eff_bump("output_filter", lock_s=0.2, fallback=1)
        return None
    if not lossless and not save_raw(path, so):  # the raw copy is written only once the filter is certain to apply
        A.eff_bump("output_filter", lock_s=0.2, fallback=1, errors=1)
        return None
    EV["output_filter_applied"] = EV.get("output_filter_applied", 0) + 1
    EV["output_filter_bytes_saved"] = EV.get("output_filter_bytes_saved", 0) + old - len(new.encode())
    A.eff_bump("output_filter", lock_s=0.2, applied=1, bytes_in=old, bytes_out=len(new.encode()))
    return {**resp, "stdout": new}


def cold_notice(d, st):
    """H3: the main thread's prompt cache expired while idle; warn once per idle gap."""
    tp = d.get("transcript_path")
    if not isinstance(tp, str) or not cv("cache.cold_notice", True):
        return
    try:
        with open(tp, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 300_000))
            tail = f.read().splitlines()
    except OSError:
        return
    for line in reversed(tail):
        try:
            o = json.loads(line)
            u = (o.get("message") or {}).get("usage")
        except (ValueError, AttributeError):
            continue
        if not isinstance(u, dict):
            continue
        cc = u.get("cache_creation") if isinstance(u.get("cache_creation"), dict) else {}
        req = o.get("promptCacheRequested")
        ttl = {"1h": 3600, "5m": 300}.get(req) or (3600 if (cc.get("ephemeral_1h_input_tokens") or 0) > 0
                                                  else 300 if (cc.get("ephemeral_5m_input_tokens") or 0) > 0 else 0)
        try:
            from datetime import datetime
            ts = datetime.fromisoformat(str(o.get("timestamp")).replace("Z", "+00:00")).timestamp()
            tok = sum(int(u.get(k) or 0) for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
        except (ValueError, TypeError):
            return
        gap = time.time() - ts
        if ttl and gap > ttl and tok >= cv("abs_tokens.monitor", 150000) and st.get("cold_ts") != ts:
            st["cold_ts"] = ts
            return (f"CACHE cold: idle {int(gap // 60)} min > TTL {ttl // 60} min; this request re-writes up to ~{tok} context tokens "
                    "[ESTIMATE; a prefix shared with other sessions may still be cached]. If the older context is not needed for what follows, recommend /clear (or /compact) so later turns carry less.")
        return


def main():
    if os.path.exists(os.path.join(R, "OFF")) or os.environ.get("AAR_OFF") == "1":
        return
    d = json.load(sys.stdin)
    ev = d.get("hook_event_name")
    sid = str(d.get("session_id") or "")
    if not A.valid_sid(sid):
        return
    main_agent = "agent_id" not in d
    cfg = A.load_config()[0]
    CFG.update(cfg)
    sdir = os.path.join(R, "state", sid)
    os.makedirs(sdir, mode=0o700, exist_ok=True)
    lock(sdir)
    st = get(sdir, "state.json", {})
    cn = get(sdir, "canary.json", {"checks": {}})
    EV.update(get(sdir, "events.json", dict.fromkeys(EV_KEYS, 0)))
    FILES[os.path.join(sdir, "events.json")] = (EV, FILES[os.path.join(sdir, "events.json")][1])
    cn.setdefault("checks", {})
    global TURN
    TURN = st.get("turns", 0)
    cwd = d.get("cwd") or ""
    try:
        if not main_agent:
            record_agent(sdir, d)
            touch_active(st, d)
        lg0 = (EV.get("loop_repeats", 0), EV.get("dup_reads", 0))
        handle(ev, d, cfg, sdir, st, cn, cwd, main_agent)
        co0 = set(st.get("coach") or ())
        if ev in ("PreToolUse", "PostToolUse") and not DENIED:
            try:
                coach(ev, d, st)
            except Exception:
                pass
        if main_agent and cfg.get("learn", {}).get("enabled", False) and ev in ("PreToolUse", "PostToolUse", "PostToolUseFailure") and not DENIED:
            try:  # operational learning: structured fields of already-handled events only (no file reads unless something is observed)
                ex = [("coach", k) for k in set(st.get("coach") or ()) - co0]
                ex += [("loop", d.get("tool_name"), d.get("tool_input"))] * (EV.get("loop_repeats", 0) > lg0[0])
                ex += [("dup_read",)] * (EV.get("dup_reads", 0) > lg0[1])
                if ex or (d.get("tool_name") == "Bash" and ev != "PreToolUse"):
                    import learn
                    if not st.get("proj") and st.get("ws"):  # learning switched on after SessionStart: resolve once, from the SessionStart cwd
                        st["proj"] = learn.project_root(st["ws"])
                    if st.get("proj"):  # set once at SessionStart; no SessionStart seen = nothing is learned (never per-event cwd)
                        learn.hook(R, cfg, sid, st["proj"], ev, d, ex)
            except Exception:
                pass
        emit(ev)
    finally:
        flush()
        LOCK.release()


def handle(ev, d, cfg, sdir, st, cn, cwd, main_agent):
    tn = d.get("tool_name") or ""
    ti = d.get("tool_input") or {}
    scratch = d.get("scratchpad_dir")
    scratch = scratch if isinstance(scratch, str) and scratch else None
    if ev in ("PreToolUse", "PostToolUse", "PostToolUseFailure") or (ev == "PostCompact" and main_agent):
        try:
            loop_guard(ev, d, sdir, cwd)
        except Exception:
            pass
        if ev == "PostToolUse":
            _filter(d)

    if ev == "PreCompact":
        if main_agent:
            st["compactions"] = st.get("compactions", 0) + 1
            st["last_compact_ts"] = time.time()
            st["compact_pending"] = 1
            for n, c in cn["checks"].items():
                pending = c.get("status") == "FAIL" and cn.get("notified", {}).get(n) != c.get("ts")
                if c.get("status") != "NOT_CHECKED" and not pending:
                    cn["checks"][n] = {**c, "status": "STALE", "phase": "pre-compact"}

    elif ev == "PostCompact" and main_agent:
        sn = st.get("sentinel")
        if sn and cv("recall.enabled", True):
            summ = d.get("compact_summary")
            if not isinstance(summ, str) or not summ.strip():
                setc(cn, "compaction", "UNKNOWN", "no compact_summary", "post-compact")
            else:
                miss = [c for c in sn.get("constraints") or [] if c.lower() not in summ.lower()]
                if has_sentinel(st, summ) and not miss:
                    setc(cn, "compaction", "PASS", "summary keeps task id and constraints", "post-compact")
                else:
                    setc(cn, "compaction", "FAIL", ("no task id" if not has_sentinel(st, summ) else "")
                         + (f" {len(miss)} constraints missing" if miss else ""), "post-compact")
            st["rotate"] = 1  # the next prompt gets a fresh id: the expected value is never re-sent before this check
        st.pop("compact_pending", None)

    elif ev == "SubagentStart":
        ty = str(d.get("agent_type") or "")
        if ty.startswith("aar:") and ty[4:] in ROLES:
            b = mode_block(ty[4:])
            if b:
                out(ev, b)

    elif ev == "SubagentStop":
        aid = str(d.get("agent_id") or "")
        ty = str(d.get("agent_type") or agent_type(sdir, aid))
        if st.get("pending"):
            st["pending"].pop(0)
        try:
            loop_state(sdir).pop(aid, None)
        except Exception:
            pass
        text = report_from(st, d, aid)
        if text is not None:  # None = this transcript offset was already judged
            handoff(st, cn, ty, text, aid)

    elif ev == "PostToolUseFailure" and main_agent:
        if tn == "SendMessage":
            EV["sendmessage_errors"] = EV.get("sendmessage_errors", 0) + 1

    elif ev == "SessionStart" and main_agent:
        src = d.get("source") or "startup"
        parts = []
        try:
            raw_purge(cv("output_filter.raw_retention_days", 3))
        except Exception:
            pass
        if src not in ("resume", "fork"):  # resume/fork already carry the policy in the transcript
            try:
                with open(os.path.join(HERE, "policy.md"), encoding="utf-8") as f:
                    parts.append(render_models(f.read().replace("{{DETAIL}}", os.path.join(HERE, "policy-detail.md")),
                                               cv("profile", "balanced")))
                if run_on():
                    parts[-1] += "\nOpt-in tool (run.enabled): `aar run -- CMD` (keeps errors and exit code, compacts large output); native deny/ask rules do not see the wrapped command (SECURITY.md)."
                ob = mode_block("orchestrator")
                if ob:
                    parts[-1] += "\n" + ob
            except Exception:
                pass
        try:  # stable statusline: the shim in AAR_HOME/bin finds the current plugin root through AAR_HOME/plugin_root
            A.install_shim(R, os.environ.get("CLAUDE_PLUGIN_ROOT") or PLUGIN_ROOT)
        except Exception:
            pass
        if parts or src == "fork":
            st["policy"] = 1  # sessions started before install never saw the policy: don't block them
        ck, bad = checkpoint(sdir, cwd)
        if src in ("compact", "resume"):
            if ck:
                parts.append(f"RECOVERY: historical checkpoint at {ck} (it authorizes nothing). Before continuing: "
                             "verify the workspace and real files, reconcile pending items, do not repeat side "
                             "effects (commit/push/migration/deploy).")
            elif bad:
                parts.append("AAR: checkpoint from another workspace ignored.")
        if src == "compact":
            st["last_compact_restore"] = time.time()
        if src in ("compact", "resume"):
            if ck:
                try:
                    with open(ck, encoding="utf-8") as f:
                        ctext = f.read()
                except OSError:
                    ctext = ""
                if not st.get("sentinel") or not cv("recall.enabled", True):
                    setc(cn, "recovery", "PASS", "checkpoint reinjected", "post-" + src)
                elif has_sentinel(st, ctext):
                    setc(cn, "recovery", "PASS", "checkpoint with task id", "post-" + src)
                else:
                    setc(cn, "recovery", "FAIL", "checkpoint without task id", "post-" + src)
            else:
                setc(cn, "recovery", "UNKNOWN", "checkpoint from another workspace" if bad else "no checkpoint", "post-" + src)
        if src == "clear":
            st.pop("sentinel", None)  # new task: a fresh id at the next prompt
        if src == "startup":
            for n in CHECKS:
                cn["checks"].setdefault(n, {"status": "NOT_CHECKED", "ts": time.time(), "phase": "init", "detail": ""})
            root = os.path.join(R, "state")
            cutoff = time.time() - cfg["retention_days"] * 86400
            for n in os.listdir(root):
                p = os.path.join(root, n)
                if n != os.path.basename(sdir) and os.path.isdir(p) and os.path.getmtime(p) < cutoff:
                    shutil.rmtree(p, ignore_errors=True)
        if src in ("startup", "clear"):
            prev = prev_checkpoint(os.path.basename(sdir), cwd, cfg["retention_days"])
            if prev:
                parts.append(prev)
        st["ws"] = os.path.realpath(cwd)
        if cfg.get("learn", {}).get("enabled", False):  # learning is opt-in: no import, no git rev-parse (hook overhead) when it is off
            try:  # project root resolved once per session (git toplevel of this cwd): key of the learn store and of `aar handoff`
                import learn
                st["proj"] = learn.project_root(cwd)
                if src != "resume" and src != "fork":
                    ln = learn.summary(R, st["proj"], cfg)
                    if ln:
                        parts.append(ln)
                        EV["learn_injections"] = EV.get("learn_injections", 0) + 1
            except Exception:
                pass
        if parts:
            out(ev, "\n\n".join(parts))

    elif ev == "PreToolUse":
        p = ti.get("file_path") or ti.get("notebook_path")
        if main_agent and tn in ("Agent", "Task", "SendMessage"):
            brief_checks(tn, ti, d, st, cn, sdir)
        elif tn in EDIT_TOOLS and p:
            rp = resolve(p, cwd)
            if main_agent and st.get("policy") and not exempt(rp, cwd, sdir, scratch):
                deny_edit(st, cn, sdir, rp, is_instr(rp))
                return
            if not main_agent and is_instr(rp) and not exempt(rp, cwd, sdir, scratch):
                violation(st, cn, f"advisory subagent write global instruction {rp[:200]}", main=False)
            sc = load(os.path.join(sdir, "task.json"), {}).get("scope")
            if isinstance(sc, list) and sc:
                if in_scope(rp, cwd, sc):
                    setc(cn, "scope", "PASS", rp)
                else:
                    setc(cn, "scope", "FAIL", rp)
            elif "scope" not in cn["checks"] or cn["checks"]["scope"].get("status") == "NOT_CHECKED":
                setc(cn, "scope", "NOT_CHECKED", "no task.json")
        elif main_agent and st.get("policy"):
            if tn == "Bash":
                cmd = ti.get("command") or ""
                bad, unk = [], []  # bad: (resolved dest, strong, verb) not exempt; unk: verbs whose destination cannot be determined
                base = cd_base(cmd, cwd)  # where relative targets land; exempt()/temp_dest() still judge against the session cwd
                for x, strong, verb in bash_targets(cmd):
                    if x is None:  # destination not parseable (patch/git apply, rm without operands...): advisory as before 1.1.1
                        bad.append((None, strong, verb))
                    elif not x.startswith("/dev/"):
                        rp = resolve(x, cwd if re.search(r"[$`]", x) else base)  # an unexpanded variable may hold `..`: judged as before
                        if exempt(rp, cwd, sdir, scratch) or temp_dest(x, rp, cmd, cwd):
                            continue
                        # a plain $VAR the hook cannot expand (and the command does not assign) is missing information, not a violation; code and instruction dirs stay denied
                        if unset_plain_var(x, cmd) and not (strong and (is_instr(rp) or rp.lower().endswith(CODE_EXT))):
                            unk.append(verb)
                        else:
                            bad.append((rp, strong, verb))
                if any(v == NEST for _, _, v in bad):
                    deny_edit(st, cn, sdir, "bash " + NEST)
                    return
                ins = [rp for rp, strong, _ in bad if strong and rp and is_instr(rp)]
                if ins:
                    deny_edit(st, cn, sdir, f"bash {ins[0]}", True)
                    return
                code = [rp for rp, strong, _ in bad if strong and rp and rp.lower().endswith(CODE_EXT)]
                if code:
                    deny_edit(st, cn, sdir, f"bash {code[0]}")
                    return
                iw = INTERP.search(cmd) and INTERP_WRITE.search(cmd) and any(e in cmd.lower() for e in CODE_EXT)
                so = SELF_RT.search(cmd)
                sv = SELF_FLAG.search(cmd) and SELF_VERB.search(cmd)
                if so or sv:  # the user may do it with `!`; the orchestrator must not lift its own block
                    advisory(st, cn, sdir, f"self-override: {so.group(0).strip() if so else sv.group(0)}")
                elif iw:  # telemetry, not a block: interpreter-with-inline-code writes are a known bypass
                    advisory(st, cn, sdir, "interpreter write (heuristic)")
                elif bad:  # detail never carries the command: only verb and destination
                    advisory(st, cn, sdir, f"bash {bad[0][2]} {(bad[0][0] or '?')[:200]}")
                elif unk and (cn["checks"].get("instruction") or {}).get("status") != "FAIL":  # insufficient info: no violation, never masks a FAIL
                    setc(cn, "instruction", "UNKNOWN", f"bash {unk[0]} unresolved destination")
            elif tn.startswith("mcp__") and MCP_WRITE.search(tn.split("__")[-1]):
                advisory(st, cn, sdir, f"mcp {tn}")

        elif tn == "Bash" and not main_agent:  # subagents are not blocked, only noted (except git that hits a shared worktree)
            g = git_risky(ti.get("command") or "") if other_owners(st, str(d.get("agent_id"))) else None  # cheap pre-filter
            if g and not other_owners(st, str(d.get("agent_id")), git_target(ti.get("command") or "", cwd)):
                g = None
            if g:
                EV["git_guard_blocks"] = EV.get("git_guard_blocks", 0) + 1
                DENIED.append(1)
                print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                                         "permissionDecisionReason": GIT_REASON}}))
                return
            for x, strong, _ in bash_targets(ti.get("command") or ""):
                if strong and x and not x.startswith("/dev/") and is_instr(resolve(x, cwd)):
                    violation(st, cn, f"advisory subagent write global instruction {resolve(x, cwd)[:200]}", main=False)
                    break

    elif ev == "PostToolUse" and main_agent:
        resp = d.get("tool_response")
        if tn == "SendMessage":  # the ack is recorded (reuse/errors) but never judged: the report comes via SubagentStop
            r = resp_json(resp)
            if r is not None and r.get("success") is True and r.get("resumedAgentId"):
                EV["sendmessage_reuse"] = EV.get("sendmessage_reuse", 0) + 1
                rs = st.setdefault("resumed", {})
                rs[str(r["resumedAgentId"])] = rs.get(str(r["resumedAgentId"]), 0) + 1
                st.setdefault("pending", []).append(st.get("turns", 0))
            elif (r is not None and r.get("success") is not True) or (r is None and ERR_RE.search("\n".join(strings(resp)))):
                EV["sendmessage_errors"] = EV.get("sendmessage_errors", 0) + 1
        if tn in BUDGET_TOOLS or tn.startswith("mcp__"):
            b = get(sdir, "budget.json", {"ops": 0, "bytes": 0, "warned": False})
            raw = resp if isinstance(resp, str) else json.dumps(resp, ensure_ascii=False)
            b["ops"] = b.get("ops", 0) + 1
            b["bytes"] = b.get("bytes", 0) + len(raw.encode())
            te = b["bytes"] // 4
            if not b.get("warned") and (b["ops"] >= cfg["budget_ops"] or te >= cfg["budget_tokens_est"]):
                b["warned"] = True
                NOTES.append(f"AAR: direct discovery = {b['ops']} ops / {b['bytes']} bytes (tokens_est={te}, "
                             "estimated bytes/4) this turn. If it continues, delegate to scout (Haiku) and ask for references only.")

    elif ev == "UserPromptSubmit" and main_agent:
        am = AGENT_MSG.match(str(d.get("prompt") or ""))
        if am:  # async subagent hand-back, not a user turn: must not reset budget/turns/viol (judged at SubagentStop)
            return
        get(sdir, "budget.json", {}).update(ops=0, bytes=0, warned=False)
        lines = []
        try:  # context lifecycle: signals -> decision -> deduplicated notice (never raises, no subprocess)
            import lifecycle
            sig = lifecycle.signals(sdir, d, st, cfg, cn)
            dec = lifecycle.evaluate(sig, cfg)
            if lifecycle.gate(dec, st, time.time(), cfg, st.get("turns", 0)):
                lines.append(lifecycle.render(dec, sig, lifecycle.lang(cfg)))
        except Exception:
            pass
        try:
            cn_ = cold_notice(d, st)
            if cn_:
                lines.append(cn_)
        except Exception:
            pass
        turns = st.get("turns", 0)
        if cv("recall.enabled", True):
            for n in ("handoff", "recall", "compaction", "recovery"):  # PASS older than N turns is STALE
                c = cn["checks"].get(n)
                if c and c.get("status") == "PASS" and "turn" in c and turns - c["turn"] > cv("recall.stale_turns", 10):
                    cn["checks"][n] = {**c, "status": "STALE", "phase": "stale"}
            if not st.get("sentinel") or st.pop("rotate", None):
                again = bool(st.get("sentinel"))
                lines.append(f"Task id: {new_sentinel(st, sdir)} — include it in briefs to aar:* and in checkpoints"
                             + (" (replaces the previous one)." if again else "."))
        pend, n_exp = st.get("pending") or [], cv("handoff.pending_turns", 3)
        if any(turns - t >= n_exp for t in pend):  # no SubagentStop in time: not checked, never a FAIL
            st["pending"] = [t for t in pend if turns - t < n_exp]
            if cn["checks"].get("handoff", {}).get("status") != "FAIL":
                setc(cn, "handoff", "NOT_CHECKED", f"no SubagentStop after {n_exp} turns")
        seen = cn.setdefault("notified", {})
        fails = []
        for n, c in cn["checks"].items():
            if c.get("status") == "FAIL" and seen.get(n) != c.get("ts"):
                seen[n] = c.get("ts")
                fails.append(f"{n} ({str(c.get('detail'))[:80]})")
        if fails:
            lines.append("CANARY FAIL: " + "; ".join(fails) + " — possible degradation, verify; "
                         "it is not proof of context rot.")
        if st.get("turns", 0) > 0 and not st.get("viol") and EV.get("policy_violations", 0) < VIOL_FAIL:
            setc(cn, "instruction", "PASS", "enforced" if st.get("denied") else "previous turn without repetition")
        st["turns"] = st.get("turns", 0) + 1
        st["viol"] = 0
        st["adv"] = 0
        st["denied"] = []
        if lines:
            out(ev, "\n".join(lines))


if __name__ == "__main__":
    try:
        main()
    except BaseException:
        pass
    sys.exit(0)
