#!/usr/bin/env python3
"""aar q MODE ...: budgeted code retrieval (exists|count|files|grep|def|refs|outline|range|map). Stdlib only, no index.

Backends, in order (`auto`): `git grep` (inside a repo, paths inside cwd) -> Python walk (.gitignore via `git ls-files` in a repo,
hidden/vendor dirs skipped otherwise). rg is EXPERIMENTAL and used only with an explicit `--backend rg`. `--backend rg|git|py` forces one. The chosen one is reported in the footer.
Regex dialect: PATTERN is an extended regex (-F = literal). It must compile as a Python regex (checked up front, else exit 2);
use the portable subset `. * + ? | () [] {} ^ $ \\b \\w \\s \\d`. rg = Rust regex, git grep -E = POSIX ERE (`\\d` is rewritten to
[0-9]), py = Python re; lookaround/backreferences work only with `--backend py` and are rejected (printed) by the others.
Ignore rules: rg/git grep/py-in-repo honor .gitignore; naming an ignored file explicitly still searches it with rg/py but not with git grep.
Glob syntax is the same everywhere (implemented here for py/git, passed through for rg): `*` and `?` never cross '/', `**/` matches
any directories, `[abc]` classes. A glob with '/' is anchored at the cwd and cannot be combined with PATH (exit 2); a glob without '/'
matches the file name at any depth and is applied under each PATH.
VERIFICATION LIMIT: the rg backend (EXPERIMENTAL, explicit only) is verified only against a fake `rg` script (the real-rg test is skipped where rg is
absent); its flags and `path\\0LINE:text` output come from the rg manual. rg runs without --hidden (deliberate): tracked/untracked dotfiles and files in dot dirs (.env, .github/...) that git grep / py search are NOT searched by rg.
Checked on one fixture against real ripgrep 14.1.1: that is the only divergence found (plus: rg/git skip binary silently, py reports it). git and py are tested for real.
Exit codes: 0 match, 1 no match, 2 error (backend/stderr/timeouts are printed, never swallowed)."""
import argparse
import fnmatch
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import time

MODES = ("exists", "count", "files", "grep", "def", "refs", "outline", "range", "map")
TIMEOUT = 30          # seconds per backend call
LINE_MAX = 200        # chars of a matched line shown
SKIP_DIRS = {"node_modules", "__pycache__", "venv"}  # plus dot-dirs; only the non-git Python walk uses this
MAX_FILE = 5_000_000  # bytes: larger files are skipped by the Python walk and by map
KEYWORDS = {"if", "for", "while", "switch", "catch", "return", "else", "sizeof", "function"}


class QError(Exception):
    pass


def _rx(*pats):
    return [re.compile(p) for p in pats]


_JS = _rx(r"^\s*(?:export\s+)?(?:default\s+)?(?:declare\s+)?(?:abstract\s+)?(?:async\s+)?(?:function\*?|class|interface|type|enum|namespace)\s+(?P<name>[\w$]+)",
          r"^\s*(?:export\s+)?(?:const|let|var)\s+(?P<name>[\w$]+)",
          r"^\s+(?:(?:public|private|protected|static|async|get|set|readonly)\s+)*(?P<name>[\w$]+)\s*\([^)]*\)\s*(?::\s*[^{]+)?\{\s*$")
_C = _rx(r"^\s*#\s*define\s+(?P<name>\w+)",
         r"^\s*(?:typedef\s+)?(?:struct|enum|union|class)\s+(?P<name>\w+)",
         r"^[A-Za-z_][\w \t\*&:<>,]*?[\s\*&](?P<name>\w+)\s*\(")
_SH = _rx(r"^\s*function\s+(?P<name>[\w.-]+)", r"^\s*(?P<name>[\w.-]+)\s*\(\)\s*\{?")
# ext -> regexes with a (?P<name>) group: definitions of that language (def and outline share them).
# shortcut: line-based regexes, not parsers (multi-line signatures, Java package-private methods, macros are missed); upgrade = ctags/ast-grep.
LANG = {
    "py": _rx(r"^\s*(?:async\s+def|def|class)\s+(?P<name>\w+)", r"^(?P<name>[A-Za-z_]\w*)\s*(?::[^=]+)?=(?!=)"),
    "go": _rx(r"^func\s+(?:\([^)]*\)\s*)?(?P<name>\w+)", r"^type\s+(?P<name>\w+)", r"^(?:var|const)\s+(?P<name>\w+)"),
    "rs": _rx(r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?(?:unsafe\s+)?(?:fn|struct|enum|trait|type|const|static|mod|union)\s+(?P<name>\w+)",
              r"^\s*macro_rules!\s+(?P<name>\w+)"),
    "java": _rx(r"^\s*(?:(?:public|private|protected|static|final|abstract|sealed)\s+)*(?:class|interface|enum|record)\s+(?P<name>\w+)",
                r"^\s*(?:(?:public|private|protected|static|final|abstract|synchronized|native|default)\s+)+[\w<>\[\],.? ]+?\s+(?P<name>\w+)\s*\("),
    "md": _rx(r"^#{1,6}\s+(?P<name>.+?)\s*#*\s*$"),
}
for _e in ("js", "jsx", "ts", "tsx", "mjs", "cjs"):
    LANG[_e] = _JS
for _e in ("c", "h", "cc", "cpp", "hpp", "cxx"):
    LANG[_e] = _C
for _e in ("sh", "bash"):
    LANG[_e] = _SH


class Ctx:
    def __init__(self, a, argv):
        self.argv, self.i, self.w, self.F, self.glob = argv, a.i, a.w, a.F, a.glob
        self.budget, self.page, self.cap = a.budget, a.page, a.max_per_file
        self.cwd = os.getcwd()
        self.backend = "py"
        self.errors, self.notes = [], []
        self.hidden_n, self.hidden_files = 0, set()
        self.skips = {}  # Python-walk skips by reason (binary, too big, unreadable): they make the result incomplete
        self.full, self.unit = "", "matches"
        self.deadline = time.monotonic() + TIMEOUT


def _run(ctx, cmd):
    """(rc, stdout bytes, stderr text) or None after recording the failure."""
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=TIMEOUT, cwd=ctx.cwd, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        ctx.errors.append(f"timeout after {TIMEOUT}s: {shlex.join(cmd)}")
    except OSError as e:
        ctx.errors.append(f"cannot run {cmd[0]}: {e}")
    else:
        return p.returncode, p.stdout, p.stderr.decode("utf-8", "replace").strip()
    return None


def _norm(p):
    return os.path.normpath(p)


def check_paths(ctx, paths):
    if ctx.glob and "/" in ctx.glob and paths:
        raise QError(f"--glob {ctx.glob!r} contains '/' (anchored at the cwd) and cannot be combined with PATH; put the directory in the glob")
    for p in paths:
        if not os.path.exists(p):
            raise QError(f"path not found: {p}")
        rp = os.path.realpath(p)
        if rp != ctx.cwd and not rp.startswith(ctx.cwd + os.sep):
            ctx.notes.append(f"path outside cwd ({ctx.cwd}): {p}")


def pick_backend(ctx, want, paths):
    inside = all(not os.path.isabs(os.path.relpath(p)) and not os.path.relpath(p).startswith("..") for p in paths)
    if want == "rg":  # never chosen by auto: experimental
        if shutil.which("rg"):
            return "rg"
        raise QError("--backend rg: rg is not on PATH")
    if want in ("auto", "git") and shutil.which("git") and inside:
        r = _run(ctx, ["git", "rev-parse", "--is-inside-work-tree"])
        if r and r[0] == 0:
            return "git"
    if want == "git":
        raise QError("--backend git: not inside a git work tree (or path outside cwd, or git missing)")
    return "py"


def _glob_re(g):
    out, i = "", 0
    while i < len(g):
        c = g[i]
        if g.startswith("**/", i):
            out, i = out + "(?:.*/)?", i + 3
            continue
        if g.startswith("**", i):
            out, i = out + ".*", i + 2
            continue
        j = g.find("]", i + 2) if c == "[" else -1
        if j > 0:
            body = g[i + 1:j].replace("\\", "\\\\")
            out, i = out + "[" + ("^" + body[1:] if body[:1] in "!^" else body) + "]", j + 1
            continue
        out += "[^/]*" if c == "*" else "[^/]" if c == "?" else re.escape(c)
        i += 1
    return re.compile(out)


def glob_ok(path, g):
    return bool(_glob_re(g).fullmatch(path if "/" in g else os.path.basename(path)))


def list_files(ctx, paths, glob=None):
    """Sorted file list under paths (files as given). Honors .gitignore through `git ls-files` when the dir is in a repo."""
    out = set()
    for p in paths or ["."]:
        if os.path.isfile(p):
            out.add(_norm(p))
            continue
        r = _run(ctx, ["git", "-C", p, "ls-files", "-co", "--exclude-standard", "-z"]) if shutil.which("git") else None
        if r and r[0] == 0:
            out |= {_norm(os.path.join(p, f)) for f in r[1].decode("utf-8", "replace").split("\0") if f
                    and os.path.isfile(os.path.join(p, f))}
            continue
        def onerr(e):
            ctx.skips["unreadable dirs"] = ctx.skips.get("unreadable dirs", 0) + 1
        for d, dirs, fs in os.walk(p, onerror=onerr):
            if time.monotonic() > ctx.deadline:
                ctx.errors.append(f"timeout after {TIMEOUT}s walking {p}; narrow the PATH or use --glob")
                break
            dirs[:] = [x for x in dirs if not x.startswith(".") and x not in SKIP_DIRS]
            out |= {_norm(os.path.join(d, f)) for f in fs if not f.startswith(".")}
    return sorted(f for f in out if not glob or glob_ok(f, glob))


def read_text(path, cap=MAX_FILE, ctx=None):
    """Lines of a text file, or None when binary/unreadable/too big (counted in ctx.skips when ctx is given)."""
    def skip(why):
        if ctx is not None:
            ctx.skips[why] = ctx.skips.get(why, 0) + 1

    try:
        st = os.stat(path)
        if not stat.S_ISREG(st.st_mode):  # FIFOs/devices would block
            return skip("not a regular file")
        if st.st_size > cap:
            return skip(f"over {cap // 1_000_000} MB")
        with open(path, "rb") as f:
            data = f.read()
    except OSError:
        return skip("unreadable files")
    if b"\0" in data[:8192]:
        return skip("binary")
    return data.decode("utf-8", "replace").replace("\r\n", "\n").split("\n")


def _regex(ctx, pat):
    if not pat:
        raise QError("empty pattern")
    if ctx.F:
        return re.escape(pat)
    try:
        re.compile(pat)
    except re.error as e:
        raise QError(f"invalid regex {pat!r}: {e} (use -F for a literal; dialect notes: aar q -h)")
    return pat


def git_pat(ctx, pat):
    """Pattern as git grep -E must receive it: `\\d`/`\\D` rewritten outside brackets; escapes whose meaning differs between
    Python re and glibc ERE (`\\t`, `\\x41`, `\\<`, any backslash class inside [...]) are rejected, never silently mistranslated."""
    if ctx.F:
        return pat
    out, i, inb = "", 0, False
    while i < len(pat):
        c = pat[i]
        if c == "\\" and i + 1 < len(pat):
            n = pat[i + 1]
            if inb and (n.isalnum() or n in "<>`'"):
                raise QError(f"git backend: escape \\{n} inside [...] means different things in Python and ERE; use --backend py or write the characters out")
            if not inb and n in "dD":
                out += "[0-9]" if n == "d" else "[^0-9]"
            elif not inb and ((n.isalpha() and n not in "bBwWsS") or n in "<>`'"):
                raise QError(f"git backend: escape \\{n} is not portable (Python re vs ERE); use --backend py or write the character out")
            else:
                out += c + n
            i += 2
            continue
        inb = (c == "[") or (inb and c != "]")
        out += c
        i += 1
    return out


def search(ctx, pat, paths):
    """[(path, line, text)] sorted. Errors/stderr go to ctx.errors / ctx.notes."""
    rx = _regex(ctx, pat)
    b = ctx.backend
    if b == "py":
        flags = re.I if ctx.i else 0
        core = f"(?<!\\w)(?:{rx})(?!\\w)" if ctx.w else rx
        c, out = re.compile(core, flags), []
        for f in list_files(ctx, paths, ctx.glob):
            if time.monotonic() > ctx.deadline:
                ctx.errors.append(f"timeout after {TIMEOUT}s in the Python walk; narrow the PATH or use --glob")
                break
            lines = read_text(f, ctx=ctx)
            out += [(f, n, t) for n, t in enumerate(lines or [], 1) if c.search(t)]
        return sorted(out)
    fl = ["-i"] * ctx.i + ["-w"] * ctx.w
    if b == "rg":
        cmd = (["rg", "-n", "-H", "--null", "--no-heading", "--color", "never"] + fl + (["-F"] if ctx.F else [])
               + (["-g", ctx.glob] if ctx.glob else []) + ["-e", pat, "--"] + (paths or ["."]))
    else:
        gp = git_pat(ctx, pat)
        cmd = (["git", "grep", "-n", "-I", "-z", "--no-color", "--untracked", "--exclude-standard", "-F" if ctx.F else "-E"] + fl
               + ["-e", gp, "--"] + paths)
    r = _run(ctx, cmd)
    if r is None:
        return []
    rc, out, err = r
    ms = []
    for ln in out.decode("utf-8", "replace").split("\n"):
        if "\0" not in ln:
            continue
        f, _, rest = ln.partition("\0")
        num, _, txt = rest.partition("\0" if b == "git" else ":")
        if num.isdigit():
            ms.append((_norm(f), int(num), txt.rstrip("\r")))
    if rc > 1:
        ctx.errors.append(f"{b} exit {rc}: {err or 'no message'}" + ("  (try --backend py for Python regex syntax or -F)" if "regex" in err.lower() or "parse" in err.lower() else ""))
    elif err:
        ctx.notes.append(f"{b} stderr: {err}")
    if ctx.glob and b != "rg":
        ms = [m for m in ms if glob_ok(m[0], ctx.glob)]
    return sorted(ms)


def git_specs(glob, paths):
    """git pathspecs equivalent to PATHS filtered by --glob (pathspecs are OR-ed, so each path gets the glob appended)."""
    if not glob:
        return list(paths)
    if "/" in glob:  # cwd-anchored, never combined with PATH (check_paths)
        return [":(glob)" + glob]
    out = [f":(glob){p.rstrip('/')}/**/{glob}" for p in paths if os.path.isdir(p)] + [p for p in paths if not os.path.isdir(p) and glob_ok(p, glob)]
    return out if paths else [":(glob)**/" + glob]


def full_cmd(ctx, kind, pat, paths):
    """The exact unbudgeted search equivalent (kind: n lines | c counts | l files)."""
    fl = ["-i"] * ctx.i + ["-w"] * ctx.w
    if ctx.backend == "rg":
        c = ["rg", "-" + kind] + fl + (["-F"] if ctx.F else []) + (["-g", ctx.glob] if ctx.glob else []) + ["-e", pat, "--"] + (paths or ["."])
    elif ctx.backend == "git":
        c = ["git", "grep", "-" + kind, "--untracked", "--exclude-standard", "-F" if ctx.F else "-E"] + fl + ["-e", git_pat(ctx, pat), "--"] + git_specs(ctx.glob, paths)
    else:
        if ctx.glob and "/" in ctx.glob:  # grep --include only sees base names
            return shlex.join(["find", ".", "-type", "f", "-path", "./" + ctx.glob, "-exec", "grep", "-I" + kind + ("F" if ctx.F else "E")] + fl
                              + ["-e", pat]) + " {} +"  # {} and + are find syntax: appended unquoted, never by rewriting the quoted pattern
        c = (["grep", "-rI" + kind + ("F" if ctx.F else "E")] + fl + ["--exclude-dir=" + d for d in (".git", *sorted(SKIP_DIRS))]
             + (["--include=" + ctx.glob] if ctx.glob and "/" not in ctx.glob else []) + ["-e", pat, "--"] + (paths or ["."]))
    return shlex.join(c)


def clip(t, n=LINE_MAX):
    t = t.rstrip()
    return t if len(t) <= n else t[:n] + f"...(+{len(t) - n} chars)"


def classify(path, text):
    """Defined name on this line for the file's language, else None."""
    for r in LANG.get(os.path.splitext(path)[1][1:], ()):
        m = r.match(text)
        if m and m.group("name") not in KEYWORDS:
            return m.group("name")
    return None


def match_items(ctx, ms, context=0):
    """Pager items (group, text, n matches, file key) of matches grouped by file; honors --max-per-file and -C."""
    by = {}
    for p, n, t in ms:
        by.setdefault(p, []).append((n, t))
    items = []
    for p in sorted(by):
        rows = by[p][:ctx.cap] if ctx.cap else by[p]
        if len(rows) < len(by[p]):
            ctx.hidden_n += len(by[p]) - len(rows)
            ctx.hidden_files.add(p)
        lines = (read_text(p) or []) if context else []
        if not lines:
            items += [(p, f"  {n}: {clip(t)}", 1, p) for n, t in rows]
            continue
        hit, blocks = {n for n, _ in rows}, []
        for n, _ in rows:
            lo, hi = max(1, n - context), min(len(lines), n + context)
            if blocks and lo <= blocks[-1][1] + 1:
                blocks[-1][1] = max(blocks[-1][1], hi)
            else:
                blocks.append([lo, hi])
        for k, (lo, hi) in enumerate(blocks):
            txt = "\n".join(f"  {n}{':' if n in hit else '-'} {clip(lines[n - 1])}" for n in range(lo, hi + 1))
            items.append((p, ("  --\n" if k else "") + txt, sum(lo <= n <= hi for n in hit), p))
    return items


def paginate(items, budget):
    pages, size, last = [[]], 0, None
    for it in items:
        g, t = it[0], it[1]
        s = len(t.encode()) + 1 + (len(g.encode()) + 1 if g is not None and g != last else 0)
        if pages[-1] and size + s > budget:
            pages.append([])
            size, last = 0, None
            s = len(t.encode()) + 1 + (len(g.encode()) + 1 if g is not None else 0)
        pages[-1].append(it)
        size += s
        last = g
    return pages


def next_cmd(ctx, page):
    a, out, skip = ctx.argv, [], False
    for x in a:
        if skip:
            skip = False
        elif x == "--page":
            skip = True
        elif not x.startswith("--page="):
            out.append(x)
    i = out.index("--") if "--" in out else len(out)  # options must stay before `--`
    return "aar q " + shlex.join(out[:i] + ["--page", str(page)] + out[i:])


def finish(ctx, items, found=None, head=(), none_msg="no matches"):
    pages = paginate(items, ctx.budget)
    if not 1 <= ctx.page <= len(pages):
        raise QError(f"page {ctx.page} does not exist (1..{len(pages)})")
    shown = pages[ctx.page - 1]
    found = bool(items) if found is None else found
    for h in head:
        print(h)
    last = None
    for g, t, _, _ in shown:
        if g is not None and g != last:
            print(g)
        last = g
        print(t)
    if not found:
        print(none_msg)
    om = [it for pg in pages if pg is not shown for it in pg]
    n, files = sum(it[2] for it in om) + ctx.hidden_n, {it[3] for it in om} | ctx.hidden_files
    why = []
    if len(pages) > 1:
        why.append(f"page {ctx.page}/{len(pages)}, budget {ctx.budget} bytes")
    if ctx.hidden_n:
        why.append(f"--max-per-file {ctx.cap} hid {ctx.hidden_n} matches")
    if ctx.skips:
        why.append(f"{sum(ctx.skips.values())} skipped: " + ", ".join(f"{n} {r}" for r, n in sorted(ctx.skips.items())))
    if ctx.errors:
        why.append("backend error: " + ctx.errors[0].splitlines()[0][:120])
    print("--")
    for x in ctx.notes:
        print("note: " + x)
    print("complete: " + ("no (" + "; ".join(why) + ")" if why else "yes"))
    print(f"omitted: {n} {ctx.unit}" if ctx.unit != "matches" else f"omitted: {n} matches in {len(files)} files")
    print("next page: " + (next_cmd(ctx, ctx.page + 1) if ctx.page < len(pages) else "none"))
    print("full search: " + ctx.full)
    print("backend: " + ctx.backend)
    for e in ctx.errors:
        print("error: " + e, file=sys.stderr)
    return 0 if found else 2 if ctx.errors else 1


def _split(args, need, name):
    if len(args) < need:
        raise QError(f"{name}: missing argument (see aar q -h)")
    return args[0], args[1:]


def mode_search(ctx, mode, args):
    pat, paths = _split(args, 1, mode)
    check_paths(ctx, paths)
    ctx.backend = pick_backend(ctx, ctx.want, paths)
    kind = {"exists": "l", "count": "c", "files": "l"}.get(mode, "n")
    ctx.full = full_cmd(ctx, kind, pat, paths)
    ms = search(ctx, pat, paths)
    if mode == "exists":
        if not ms:
            return finish(ctx, [], head=["no"], none_msg="")
        p, n, t = ms[0]
        return finish(ctx, [], found=True, head=[f"yes: {len({m[0] for m in ms})} files, {len(ms)} matching lines; first: {p}:{n}: {clip(t, 120)}"])
    if mode == "count":
        by = {}
        for m in ms:
            by[m[0]] = by.get(m[0], 0) + 1
        items = [(None, f"  {p}: {c}", c, p) for p, c in sorted(by.items(), key=lambda x: (-x[1], x[0]))]
        return finish(ctx, items, head=[f"total: {len(ms)} matches in {len(by)} files (largest first)"] if ms else [])
    if mode == "files":
        ctx.unit = "files"
        return finish(ctx, [(None, p, 1, p) for p in sorted({m[0] for m in ms})])
    return finish(ctx, match_items(ctx, ms, ctx.context))


def mode_symbol(ctx, mode, args):
    sym, paths = _split(args, 1, mode)
    ctx.F = ctx.w = True
    ctx.i = False
    check_paths(ctx, paths)
    ctx.backend = pick_backend(ctx, ctx.want, paths)
    ctx.full = full_cmd(ctx, "n", sym, paths)
    ms = search(ctx, sym, paths)
    isdef = lambda m: (classify(m[0], m[2]) == sym) or (m[0].endswith(".md") and classify(m[0], m[2]) and sym in classify(m[0], m[2]))  # noqa: E731
    defs = [m for m in ms if isdef(m)]
    other = [m for m in ms if not isdef(m)]
    use, rest = (defs, other) if mode == "def" else (other, defs)
    hint = f"no {'definitions' if mode == 'def' else 'references'} of {sym}; {len(rest)} {'other occurrences (aar q refs ' if mode == 'def' else 'definitions (aar q def '}{shlex.quote(sym)})"
    return finish(ctx, match_items(ctx, use), none_msg=hint)


def mode_outline(ctx, args):
    f, _ = _split(args, 1, "outline")
    check_paths(ctx, [f])
    if os.path.splitext(f)[1][1:] not in LANG:
        raise QError(f"outline: no rules for {os.path.splitext(f)[1] or 'this file type'} (supported: {', '.join(sorted(LANG))}); use `aar q grep` instead")
    lines = read_text(f, 50_000_000)
    if lines is None:
        raise QError(f"cannot read {f} as text (binary or unreadable)")
    items, fence = [], False
    for n, t in enumerate(lines, 1):
        if f.endswith(".md") and t.lstrip().startswith("```"):
            fence = not fence
        if not fence and classify(f, t):
            ind = len(t) - len(t.lstrip())
            items.append((None, f"{n:>6}  {' ' * min(ind, 12)}{clip(t.strip(), 100)}", 1, f))
    ctx.backend, ctx.unit = "python (line regexes)", "symbols"
    ctx.full = shlex.join(["grep", "-nE", r"^\s*(def|class|function|func|fn|struct|interface|type|#+) ", f])
    return finish(ctx, items, none_msg="no symbols found")


def mode_range(ctx, args):
    if len(args) != 3 or not all(x.isdigit() for x in args[1:]) or not 1 <= int(args[1]) <= int(args[2]):
        raise QError("range: usage `aar q range FILE A B` with 1 <= A <= B")
    f, a, b = args[0], int(args[1]), int(args[2])
    check_paths(ctx, [f])
    lines = read_text(f, 100_000_000)
    if lines is None:
        raise QError(f"cannot read {f} as text (binary or unreadable)")
    total = len(lines) - (lines[-1] == "")
    ctx.backend, ctx.unit = "python", "lines"
    ctx.full = f"sed -n '{a},{b}p' {shlex.quote(f)}"
    ctx.notes.append(f"{f}: {total} lines" + (f"; B clipped to {total}" if b > total else ""))
    items = [(None, f"{n:>6}  {lines[n - 1]}", 1, n) for n in range(a, min(b, total) + 1)]
    return finish(ctx, items, none_msg=f"{f} has only {total} lines")


def mode_map(ctx, args):
    check_paths(ctx, args)
    ctx.backend, ctx.unit = "python (git ls-files when in a repo)", "files"
    ctx.full = "git ls-files" if shutil.which("git") else "find . -type f"
    items = []
    for f in list_files(ctx, args, ctx.glob):
        if time.monotonic() > ctx.deadline:
            ctx.errors.append(f"timeout after {TIMEOUT}s while reading files; narrow the PATH")
            break
        lines = read_text(f, ctx=ctx) if os.path.splitext(f)[1][1:] in LANG else None
        names = [classify(f, t) for t in (lines or []) if t[:1] not in (" ", "\t", "")] if lines else []
        names = [x for x in names if x]
        shown = ", ".join(names[:6]) + (f" (+{len(names) - 6})" if len(names) > 6 else "")
        d = os.path.dirname(f)
        items.append(((d + "/") if d else "./", f"  {os.path.basename(f)}" + (f": {shown}" if shown else ""), 1, f))
    return finish(ctx, items, none_msg="no files")


def main(argv):
    rc = _main(argv)
    try:  # efficiency counters (fail-open; absent in older aarlib)
        import aarlib
        aarlib.eff_bump("q", eligible=1, applied=int(rc < 2), errors=int(rc == 2))
    except Exception:
        pass
    return rc


def _main(argv):
    ap = argparse.ArgumentParser(prog="aar q", description="Budgeted retrieval. Modes: " + " ".join(MODES)
                                 + ". `exists|count|files|grep PATTERN [PATH...]`, `def|refs SYMBOL [PATH...]`, `outline FILE`, "
                                 "`range FILE A B`, `map [PATH...]`. `files --glob G` lists by name. Footer: complete/omitted/next page/full search/backend.",
                                 epilog="Regex: extended syntax, must compile as Python re; -F for literal. Backend dialect notes: plugin/runtime/retrieval.py docstring.")
    ap.add_argument("mode", choices=MODES)
    ap.add_argument("args", nargs="*")
    ap.add_argument("-i", action="store_true", help="ignore case")
    ap.add_argument("-w", action="store_true", help="whole words")
    ap.add_argument("-F", action="store_true", help="PATTERN is a literal")
    ap.add_argument("-C", dest="context", type=int, default=0, help="context lines (grep)")
    ap.add_argument("--glob", help="file-name/path glob filter")
    ap.add_argument("--budget", type=int, help="max bytes of output per page (config retrieval.budget, default 6000)")
    ap.add_argument("--max-per-file", type=int, default=0, help="show at most N matches per file")
    ap.add_argument("--page", type=int, default=1)
    ap.add_argument("--backend", choices=("auto", "rg", "git", "py"), default="auto")
    a = ap.parse_intermixed_args(argv)
    if a.budget is None:
        try:
            import aarlib
            a.budget = int(aarlib.load_config()[0].get("retrieval", {}).get("budget", 6000))
        except Exception:
            a.budget = 6000
    if a.budget < 200 or a.page < 1 or a.max_per_file < 0 or a.context < 0:
        ap.error("--budget >= 200, --page >= 1, --max-per-file >= 0, -C >= 0")
    ctx = Ctx(a, list(argv))
    ctx.want, ctx.context = a.backend, a.context
    try:
        if a.mode in ("exists", "count", "grep") or (a.mode == "files" and not (a.glob and not a.args)):
            return mode_search(ctx, a.mode, a.args)
        if a.mode == "files":  # glob only
            ctx.backend, ctx.unit = "python (git ls-files when in a repo)", "files"
            ctx.full = shlex.join(["git", "ls-files", "-co", "--exclude-standard", "--"] + git_specs(a.glob, []))
            fs = list_files(ctx, [], a.glob)
            return finish(ctx, [(None, p, 1, p) for p in fs])
        if a.mode in ("def", "refs"):
            return mode_symbol(ctx, a.mode, a.args)
        return {"outline": mode_outline, "range": mode_range, "map": mode_map}[a.mode](ctx, a.args)
    except QError as e:
        print("error: " + str(e), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
