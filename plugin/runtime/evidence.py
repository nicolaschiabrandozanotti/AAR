#!/usr/bin/env python3
"""`aar evidence`: compact evidence pack (commits, diffstat, bounded diff, command results, referenced files) for a reviewer or
auditor that has Read/Grep/Glob but no shell. Read-only on the repo (the --run commands are the caller's own). Stdlib only."""
import argparse, os, re, subprocess, sys

RUN_TIMEOUT = 600
TAIL_LINES = 30
INLINE_MAX = 8 * 1024
SKIP = re.compile(r"(^|/)(package-lock\.json|yarn\.lock|pnpm-lock\.yaml|poetry\.lock|Cargo\.lock|uv\.lock|node_modules/|dist/|build/)|\.min\.(js|css)$|\.map$")
ENV = dict(os.environ, GIT_OPTIONAL_LOCKS="0", LC_ALL="C", GIT_PAGER="cat", NO_COLOR="1")


DOCS = re.compile(r"(^|/)docs/|\.(md|rst|txt)$", re.I)
TESTS = re.compile(r"(^|/)(tests?|benchmarks?)/|(^|/)test_[^/]*$|_test\.[a-z]+$")


def rank(f):
    """0 plugin/, 1 other code, 2 tests/benchmarks, 3 docs; stable by name inside a rank."""
    return 3 if DOCS.search(f) else 2 if TESTS.search(f) else 0 if f.startswith("plugin/") else 1


def git(repo, *a):
    r = subprocess.run(["git", "-C", repo, "-c", "core.quotepath=off", "--no-pager"] + list(a), capture_output=True, text=True, errors="replace", env=ENV, stdin=subprocess.DEVNULL)
    if r.returncode:
        raise RuntimeError("git %s failed: %s" % (a[0], r.stderr.strip().splitlines()[-1] if r.stderr.strip() else r.returncode))
    return r.stdout


def run_cmd(repo, cmd):
    try:
        r = subprocess.run(cmd, shell=True, cwd=repo, capture_output=True, text=True, errors="replace", timeout=RUN_TIMEOUT, env=ENV, stdin=subprocess.DEVNULL)
        out, code = (r.stdout or "") + (r.stderr or ""), str(r.returncode)
    except subprocess.TimeoutExpired as e:
        raw = e.stdout or b""
        out, code = (raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw), "timeout after %d s" % RUN_TIMEOUT
    return code, out.splitlines()[-TAIL_LINES:]


def referenced(label, path):
    try:
        n = os.path.getsize(path)
    except OSError:
        return ["%s: %s [missing]" % (label, path)]
    if n < INLINE_MAX:
        with open(path, encoding="utf-8", errors="replace") as f:
            return ["%s: %s (%d bytes, inlined)" % (label, path, n), "```", f.read().rstrip("\n"), "```"]
    return ["%s: %s (%d bytes, not inlined; Read it)" % (label, path, n)]


def build(repo, base, head, runs=(), findings=None, decisions=None, max_diff_kb=120):
    for ref in (base, head):
        git(repo, "rev-parse", "--verify", ref + "^{commit}")
    rng = "%s...%s" % (base, head)
    o = ["# Evidence pack", "repo: %s" % os.path.basename(os.path.abspath(repo)), "range: %s (merge-base diff)" % rng, "",
         "## Scope (commits)", git(repo, "log", "--oneline", "%s..%s" % (base, head)).rstrip() or "(no commits)", "",
         "## Diffstat", git(repo, "diff", "--no-renames", "--stat", rng).rstrip() or "(no changes)", "", "## Diff (code first, then tests, then docs)"]
    numstat = [l.split("\t", 2) for l in git(repo, "diff", "--no-renames", "--numstat", rng).splitlines() if l.count("\t") >= 2]
    budget, used = max_diff_kb * 1024, 0
    for add_, rem, f in sorted(numstat, key=lambda x: (rank(x[2]), x[2])):
        if add_ == "-":
            o.append("[omitted: %s (binary), reason: binary file]" % f)
            continue
        if SKIP.search(f):
            o.append("[omitted: %s (%d lines), reason: generated or vendored file]" % (f, int(add_) + int(rem)))
            continue
        d = git(repo, "diff", "--no-renames", rng, "--", f)
        if used + len(d.encode("utf-8")) > budget:
            o.append("[omitted: %s (%d diff lines), reason: over the %d KB diff budget; Read the file or run git show]" % (f, d.count("\n"), max_diff_kb))
            continue
        used += len(d.encode("utf-8"))
        o.append(d.rstrip("\n"))
    o += ["", "## Commands (exit code and last %d lines)" % TAIL_LINES]
    for c in runs:
        code, tail = run_cmd(repo, c)
        o += ["$ " + c, "exit: " + code] + ["    " + x for x in tail] + [""]
    if not runs:
        o.append("(no --run commands)")
    if findings or decisions:
        o += ["", "## Referenced files"]
        for label, p in (("findings", findings), ("decisions", decisions)):
            if p:
                o += referenced(label, p)
    return "\n".join(o) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(prog="aar evidence", description="Compact evidence pack for a reviewer/auditor without a shell")
    ap.add_argument("--base", required=True)
    ap.add_argument("--head", default="HEAD")
    ap.add_argument("--run", action="append", default=[], metavar="CMD", help="validation command; use one --run per suite (the last %d output lines of each are kept)" % TAIL_LINES)
    ap.add_argument("--findings")
    ap.add_argument("--decisions")
    ap.add_argument("--out")
    ap.add_argument("--max-diff-kb", type=int, default=120)
    ap.add_argument("--repo", default=os.getcwd())
    a = ap.parse_args(argv)
    try:
        text = build(a.repo, a.base, a.head, a.run, a.findings, a.decisions, max(1, a.max_diff_kb))
    except (RuntimeError, OSError) as e:
        print("evidence: %s" % e, file=sys.stderr)
        return 2
    if a.out:
        tmp = "%s.tmp.%d" % (a.out, os.getpid())
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, a.out)
        print("%s (%d bytes)" % (a.out, len(text.encode("utf-8"))))
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
