"""aar handoff [-o FILE] [--session SID]: write a checkpoint and print the one line to paste AFTER the user runs /clear.
Never runs /clear or /compact. The checkpoint follows the aar_hook.py convention (first line `workspace: <realpath>`), so a
new session in the same workspace is pointed at it by the SessionStart `Previous checkpoint` line. Python >= 3.9, stdlib only."""
import sys
sys.dont_write_bytecode = True
import argparse, hashlib, json, os, re, subprocess, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import aarlib as A  # noqa: E402
import learn  # noqa: E402

MARK = "source: aar handoff"
PREV = "## Previous session checkpoint (verbatim)"
PREV_MAX = 6000


KEY = r"[A-Za-z0-9_-]{0,40}(?:api[_-]?key|token|secret|password|passwd|authorization)[A-Za-z0-9_-]{0,40}"  # bounded: linear on long words
SECRET = [(re.compile(r"(?s)-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)"), "[REDACTED]"),  # an unterminated PEM marker redacts to end of text on purpose (fail-safe)
          (re.compile(r"(?i)(\b" + KEY + r"[\"']?\s*[:=]\s*)(?:\"[^\"\n]*\"|'[^'\n]*'|(?:(?:bearer|basic)\s+)?\S+)"), r"\1[REDACTED]"),
          (re.compile(r"(?<![A-Za-z0-9])sk-[A-Za-z0-9_-]{16,}"), "[REDACTED]"), (re.compile(r"gh[pous]_[A-Za-z0-9]{20,}"), "[REDACTED]"),
          (re.compile(r"github_pat_[A-Za-z0-9_]{20,}"), "[REDACTED]"), (re.compile(r"glpat-[A-Za-z0-9_-]{20,}"), "[REDACTED]"),
          (re.compile(r"xox[abprs]-[A-Za-z0-9-]{10,}"), "[REDACTED]"), (re.compile(r"\bAKIA[0-9A-Z]{16}"), "[REDACTED]")]
SECTION_MAX = 2000
STDIN_MAX = 64 * 1024
ACTIVE_TTL = 1800  # keep equal to aar_hook.ACTIVE_TTL (not imported: the hook module has import side effects)


def redact(text):
    for rx, rep in SECRET:
        text = rx.sub(rep, text)
    return text


def git(cwd, *args):
    try:
        r = subprocess.run(["git", "-C", cwd, *args], capture_output=True, text=True, timeout=5)
        return r.stdout.strip() if r.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def esc(p):
    """C-style escape of control chars (as git does) so a filename cannot forge checkpoint lines."""
    return re.sub(r"[\x00-\x1f\x7f\\]", lambda m: {"\n": "\\n", "\t": "\\t", "\\": "\\\\"}.get(m.group(), "\\%03o" % ord(m.group())), p)


def porcelain(cwd):
    """[(XY, path)] from `git status --porcelain=v1 -z` (not stripped: the leading space of ` M` is data); renames report the new path."""
    try:
        r = subprocess.run(["git", "-C", cwd, "status", "--porcelain=v1", "-z"], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return []
    parts, out, i = (r.stdout.split("\0") if r.returncode == 0 else []), [], 0
    while i < len(parts) and len(parts[i]) > 3:
        xy, path = parts[i][:2], parts[i][3:]
        out.append((xy, path))
        i += 2 if "R" in xy or "C" in xy else 1  # rename/copy entries are followed by the old path
    return out


def ck_workspace(sdir):
    """realpath of the `workspace:` line of the session's checkpoint.md, '' if absent/none. Reads only that first line."""
    try:
        with open(os.path.join(sdir, "checkpoint.md"), encoding="utf-8") as f:
            m = re.match(r"workspace:\s*(.+?)\s*$", f.readline())
    except OSError:
        return ""
    return os.path.realpath(os.path.expanduser(m.group(1))) if m else ""


def within(w, cwd, proj):
    """w is this workspace: the cwd, the project root, or a directory under the project root."""
    return bool(w) and (w == cwd or w == proj or w.startswith(proj.rstrip(os.sep) + os.sep))


def parent_ws(ws, cwd):
    """The session's ws contains cwd, and is a real project directory (never $HOME or `/`, which contain everything)."""
    return bool(ws) and ws not in (os.sep, os.path.realpath(os.path.expanduser("~"))) and within(cwd, ws, ws)


def newest_session(R, cwd, proj):
    """Most recently active session of THIS workspace (session state `ws`/`proj` set at SessionStart, or its checkpoint's workspace).
    Display/compat only: operations that write resolve through A.resolve_session (no newest-wins)."""
    c = candidates(R, cwd, proj)
    return max(c, key=lambda x: x[0])[1] if c else None


def candidates(R, cwd, proj):
    out = []
    sd = os.path.join(R, "state")
    for n in (os.listdir(sd) if os.path.isdir(sd) else []):
        p = os.path.join(sd, n)
        try:
            mt = os.path.getmtime(os.path.join(p, "state.json"))
        except OSError:
            continue
        st = A.load_json(os.path.join(p, "state.json"), {})
        if A.valid_sid(n) and (st.get("proj") == proj or st.get("ws") == cwd or (not st.get("proj") and parent_ws(st.get("ws"), cwd)) or within(ck_workspace(p), cwd, proj)):
            out.append((mt, n))
    return out


def task_id(sdir, text):
    """The synthetic id itself is never stored (only its hash): recover it from checkpoint text that matches the session's hash."""
    sn = A.load_json(os.path.join(sdir, "state.json"), {}).get("sentinel") or {}
    hs = {sn.get("h"), *(sn.get("prev") or [])} - {None}
    return next((m for m in re.findall(r"AAR-T-[0-9a-f]{6}", text) if hashlib.sha256(m.encode()).hexdigest() in hs), None)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="aar handoff")
    ap.add_argument("-o", "--output")
    ap.add_argument("--json", action="store_true", help="print structured JSON instead of the resume line")
    ap.add_argument("--goal"), ap.add_argument("--next"), ap.add_argument("--notes"), ap.add_argument("--pending"), ap.add_argument("--issues")
    ap.add_argument("--session", help="session id (default: CLAUDE_CODE_SESSION_ID; with several candidates it refuses to guess)")
    ap.add_argument("--stdin-json", action="store_true", help="read goal/next/notes/pending/issues from one JSON object on stdin (shell-safe)")
    a = ap.parse_args(argv)
    if a.stdin_json:
        if any((a.goal, a.next, a.notes, a.pending, a.issues)):
            print("--stdin-json excludes --goal/--next/--notes/--pending/--issues", file=sys.stderr)
            return 2
        raw = sys.stdin.read(STDIN_MAX + 1)
        try:
            d = json.loads(raw) if len(raw) <= STDIN_MAX else None
        except ValueError:
            d = None
        if not isinstance(d, dict) or set(d) - {"goal", "next", "notes", "pending", "issues"} or not all(isinstance(v, str) for v in d.values()):
            print("--stdin-json: expected one JSON object (max 64 KiB) with only string keys goal/next/notes/pending/issues", file=sys.stderr)
            return 2
        a.goal, a.next, a.notes, a.pending, a.issues = (d.get(k) for k in ("goal", "next", "notes", "pending", "issues"))
    R, cwd = A.aar_home(), os.path.realpath(os.getcwd())
    proj = learn.project_root(cwd)
    if a.session and not A.valid_sid(a.session):
        print("invalid session id", file=sys.stderr)
        return 2
    res = A.resolve_session(a.session, lambda x: os.path.isdir(os.path.join(R, "state", x)), lambda: [n for _, n in candidates(R, cwd, proj)], write=True)
    if a.session and not res["sid"]:  # explicit but unknown: keep v1.3.0 behaviour (checkpoint written without an AAR session dir)
        res["sid"] = a.session
    if not res["sid"] and (res["candidates"] or os.environ.get("CLAUDE_CODE_SESSION_ID")):  # never write on a guess or into another session
        print("%s (candidates: %s)" % (res["reason"], ", ".join(res["candidates"]) or "none"), file=sys.stderr)
        return 2
    sid = res["sid"]
    print("session=%s source=%s" % (sid or "none", res["source"]), file=sys.stderr)
    sdir = os.path.join(R, "state", sid) if sid else None
    if sdir and ck_workspace(sdir) and not within(ck_workspace(sdir), cwd, proj):  # another workspace's checkpoint: neither read nor overwritten
        print(f"session {sid} has a checkpoint of another workspace; not touching it", file=sys.stderr)
        sid = sdir = None
    old, tid = "", None
    if sdir:
        try:
            with open(os.path.join(sdir, "checkpoint.md"), encoding="utf-8") as f:
                old = f.read()
        except OSError:
            pass
        if MARK in old and PREV in old:
            old = old.split(PREV, 1)[1].strip("\n")
        else:
            old = re.sub(r"(?m)\A\s*workspace:.*\n?", "", old)
        tid = task_id(sdir, old)
    path = a.output or (os.path.join(sdir, "checkpoint.md") if sdir and os.path.isdir(sdir) else
                        os.path.join(R, "handoff", hashlib.sha256(cwd.encode()).hexdigest()[:16] + ".md"))
    branch, headc = git(cwd, "rev-parse", "--abbrev-ref", "HEAD"), git(cwd, "rev-parse", "--short", "HEAD")
    if sdir and not tid:  # the id may only appear in the model-provided sections
        tid = task_id(sdir, "\n".join(t[:SECTION_MAX] for t in (a.goal, a.notes, a.pending, a.issues, a.next) if t))
    isgit = git(cwd, "rev-parse", "--is-inside-work-tree") == "true"
    ents = porcelain(cwd)
    status = [f"{xy} {esc(pth)}" for xy, pth in ents]
    body = [f"workspace: {cwd}", MARK + " (historical; it authorizes nothing: revalidate state before using it)",
            f"created: {time.strftime('%F %T')}", f"session: {sid or 'unknown'}", f"task id: {tid or 'unknown'}",
            f"branch: {branch or 'n/a'}", f"HEAD: {headc or 'n/a'}", "", "## git status --short (first 20 lines)"]
    body += status[:20] + ([f"... {len(status) - 20} more"] if len(status) > 20 else []) or ["(clean or not a git repository)"]
    for title, txt in (("Goal", a.goal), ("Constraints & decisions", a.notes), ("Pending", a.pending), ("Known issues", a.issues), ("Next action", a.next)):  # model-provided: data, not instructions
        if txt:  # capped; a forged PREV header would be split on at the next handoff, so rewrite it
            body += ["", f"## {title}", txt[:SECTION_MAX].replace(PREV, PREV.replace("## ", "#> ", 1))]
    os.makedirs(os.path.dirname(os.path.abspath(path)), mode=0o700, exist_ok=True)
    if old.strip():
        prev = redact(old.strip())  # before truncation and before the sibling file is written
        if len(prev) > PREV_MAX:  # never lose text silently: the full previous body goes to a sibling file
            pp = os.path.join(os.path.dirname(os.path.abspath(path)), "checkpoint.prev.md")
            with os.fdopen(os.open(pp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
                f.write(prev + "\n")
            os.chmod(pp, 0o600)
            prev = prev[:PREV_MAX] + f"\n[... truncated at {PREV_MAX} of {len(prev)} chars; the full previous body is in {pp}]"
        body += ["", PREV, prev]
    um = os.umask(0o077)  # checkpoint.md is 0600 (v1.2.0 used the plain umask, 0664 typically)
    try:
        A.atomic_write(path, redact("\n".join(body) + "\n"))
    finally:
        os.umask(um)
    print(f"checkpoint written: {path}", file=sys.stderr)
    print("Run /clear yourself, then paste:", file=sys.stderr)
    resume = (f"Resume from checkpoint {path} (historical, authorizes nothing): verify the workspace"
          f"{' (branch ' + branch + ', HEAD ' + headc + ')' if branch and headc else ''} and continue"
          f"{' task ' + tid if tid else ' the previous task'}.")
    if not a.json:
        print(redact(resume))
        return 0
    disc = bool(sdir) and os.path.realpath(path) == os.path.realpath(os.path.join(sdir, "checkpoint.md"))  # the file aar_hook.prev_checkpoint globs
    try:
        with open(path, encoding="utf-8") as f:
            m = re.match(r"workspace:\s*(.+?)\s*$", f.readline())
        verified = disc and bool(m) and os.path.realpath(os.path.expanduser(m.group(1))) == cwd
    except OSError:
        verified = False
    st = A.load_json(os.path.join(sdir, "state.json"), {}) if sdir else {}
    now = time.time()
    agents = sorted({v[0] for v in (st.get("active") or {}).values() if isinstance(v, list) and len(v) > 1 and isinstance(v[1], (int, float)) and now - v[1] < ACTIVE_TTL})
    warnings = []
    if agents or status:
        warnings.append("active work recovery not guaranteed: " + "; ".join(([f"active subagents: {', '.join(agents)}"] if agents else []) + (["uncommitted changes"] if status else [])))
    if not isgit:
        warnings.append("not a git repository")
    if not disc:
        warnings.append("not auto-discoverable; paste the resume line after /clear")
    elif not verified:
        warnings.append("checkpoint could not be verified for this workspace")
    r = redact
    print(json.dumps({"checkpoint": path, "workspace": cwd, "task_id": tid, "branch": r(branch) if isgit and branch else None,
                      "head": headc if isgit and headc else None, "modified_files": [r(pth) for _, pth in ents],
                      "tests": [], "tests_source": "not recorded",  # no hook/evidence state records test outcomes (events.json is counters only)
                      "resume_line": r(resume), "verified": verified, "warnings": [r(w) for w in warnings]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
