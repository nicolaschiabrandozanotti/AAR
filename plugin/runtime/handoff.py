"""aar handoff [-o FILE] [--session SID]: write a checkpoint and print the one line to paste AFTER the user runs /clear.
Never runs /clear or /compact. The checkpoint follows the aar_hook.py convention (first line `workspace: <realpath>`), so a
new session in the same workspace is pointed at it by the SessionStart `Previous checkpoint` line. Python >= 3.9, stdlib only."""
import sys
sys.dont_write_bytecode = True
import argparse, hashlib, os, re, subprocess, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import aarlib as A  # noqa: E402
import learn  # noqa: E402

MARK = "source: aar handoff"
PREV = "## Previous session checkpoint (verbatim)"
PREV_MAX = 6000


def git(cwd, *args):
    try:
        r = subprocess.run(["git", "-C", cwd, *args], capture_output=True, text=True, timeout=5)
        return r.stdout.strip() if r.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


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
    """Most recently active session of THIS workspace (session state `ws`/`proj` set at SessionStart, or its checkpoint's workspace)."""
    best = None
    sd = os.path.join(R, "state")
    for n in (os.listdir(sd) if os.path.isdir(sd) else []):
        p = os.path.join(sd, n)
        try:
            mt = os.path.getmtime(os.path.join(p, "state.json"))
        except OSError:
            continue
        st = A.load_json(os.path.join(p, "state.json"), {})
        if A.valid_sid(n) and (st.get("proj") == proj or st.get("ws") == cwd or (not st.get("proj") and parent_ws(st.get("ws"), cwd)) or within(ck_workspace(p), cwd, proj)) and (best is None or mt > best[0]):
            best = (mt, n)
    return best[1] if best else None


def task_id(sdir, text):
    """The synthetic id itself is never stored (only its hash): recover it from checkpoint text that matches the session's hash."""
    sn = A.load_json(os.path.join(sdir, "state.json"), {}).get("sentinel") or {}
    hs = {sn.get("h"), *(sn.get("prev") or [])} - {None}
    return next((m for m in re.findall(r"AAR-T-[0-9a-f]{6}", text) if hashlib.sha256(m.encode()).hexdigest() in hs), None)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="aar handoff")
    ap.add_argument("-o", "--output")
    ap.add_argument("--session", help="session id (default: the most recently active one)")
    a = ap.parse_args(argv)
    R, cwd = A.aar_home(), os.path.realpath(os.getcwd())
    proj = learn.project_root(cwd)
    if a.session and not A.valid_sid(a.session):
        print("invalid session id", file=sys.stderr)
        return 2
    sid = a.session or newest_session(R, cwd, proj)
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
    status = git(cwd, "status", "--short").splitlines()
    body = [f"workspace: {cwd}", MARK + " (historical; it authorizes nothing: revalidate state before using it)",
            f"created: {time.strftime('%F %T')}", f"session: {sid or 'unknown'}", f"task id: {tid or 'unknown'}",
            f"branch: {branch or 'n/a'}", f"HEAD: {headc or 'n/a'}", "", "## git status --short (first 20 lines)"]
    body += status[:20] + ([f"... {len(status) - 20} more"] if len(status) > 20 else []) or ["(clean or not a git repository)"]
    os.makedirs(os.path.dirname(os.path.abspath(path)), mode=0o700, exist_ok=True)
    if old.strip():
        prev = old.strip()
        if len(prev) > PREV_MAX:  # never lose text silently: the full previous body goes to a sibling file
            pp = os.path.join(os.path.dirname(os.path.abspath(path)), "checkpoint.prev.md")
            with os.fdopen(os.open(pp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
                f.write(prev + "\n")
            os.chmod(pp, 0o600)
            prev = prev[:PREV_MAX] + f"\n[... truncated at {PREV_MAX} of {len(prev)} chars; the full previous body is in {pp}]"
        body += ["", PREV, prev]
    A.atomic_write(path, "\n".join(body) + "\n")
    print(f"checkpoint written: {path}", file=sys.stderr)
    print("Run /clear yourself, then paste:", file=sys.stderr)
    print(f"Resume from checkpoint {path} (historical, authorizes nothing): verify the workspace"
          f"{' (branch ' + branch + ', HEAD ' + headc + ')' if branch and headc else ''} and continue"
          f"{' task ' + tid if tid else ' the previous task'}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
