#!/usr/bin/env python3
"""`aar run [--budget BYTES] [--raw] (-- CMD ARGS... | -c 'shell string')` and `aar raw show ID [--lines A-B] [--grep PAT]`.
Runs the command with stdout/stderr captured in arrival order and returns its exact exit code. Output within the budget is replayed
verbatim; larger output is compacted (error/warning/failure/`path:line`/summary lines kept within the budget; overflow counted in the footer, head/tail, repeats collapsed,
JSON re-serialized by serialize.select) and the unfiltered transcript is stored 0600 under AAR_HOME/raw/run/<id>.txt.
The stored copy is the DECODED transcript, not the raw bytes: invalid UTF-8 becomes U+FFFD, a trailing CR is dropped from each line,
stderr lines carry a `[stderr] ` prefix; lines are separated by \n only (the line numbers of `raw show` match the footer counts).
Works for failing commands because no hook is involved. POSIX only (selectors on pipes). Stdlib only."""
import sys
sys.dont_write_bytecode = True
import collections, glob, hashlib, os, re, select, selectors, signal, subprocess

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import aarlib as A  # noqa: E402

HEAD, TAIL = 15, 30           # first/last units kept when the budget allows
MAXLINE, MAXERR = 400, 1000   # display width of a normal / an error line (the rest is counted, never silent)
GAP = 32                      # bytes reserved per "[... N lines omitted]" marker
FOOT = 400                    # bytes reserved for the footer (+ overflow notice)
ERR = re.compile(r"error|warn|fail|exception|traceback|assert|panic|fatal|denied|,\s*line \d+|(?<![\w.-])[\w.-]+/[\w./-]+:\d+|(?<![\w-])[\w-]+\.\w+:\d+", re.I)  # lookbehinds: linear on long token-less lines
ERR_KW = re.compile(r"error|warn|fail|exception|traceback|assert|panic|fatal|denied|line", re.I)  # cheap pre-check: ERR needs one of these or a ':'


def is_err(t):
    t = t[:2000]
    return bool((":" in t or ERR_KW.search(t)) and ERR.search(t))

SUM = re.compile(r"\b\d+\s+(?:tests?|passed|failed|passing|failing|errors?|warnings?|skipped|files? changed)\b|\bRan \d+|^\s*(?:OK|FAILED|PASSED?|FAIL)\b"
                 r"|build (?:succeeded|failed)|BUILD (?:SUCCESS|FAIL)|Test Suites:|Tests:|={3,}.*={3,}\s*$|\bFinished\b|\bDone\b", re.I)
MEM_MAX = 64 << 20            # in-memory capture cap (also bounded by 4 x the raw cap); beyond it output is streamed to the raw file
FALLBACK_MAX = 1 << 20        # raw copy not stored: output up to this is still replayed verbatim, more is shown compacted ("raw not stored")
KEEP_ERR = 1000               # streamed mode: first and last KEEP_ERR error lines (and stderr lines) are kept in memory
MAXBUF = 1 << 20              # streamed mode: a line longer than this is split (bounded memory beats exact line numbers there)
RAWID = re.compile(r"^[0-9a-f]{6,64}$")


# ---- capture ----
class Spill:
    """Output beyond the memory cap: streamed line by line to a temp raw file (decoded transcript, hashed on the way) while only line
    counts, the first lines, the last lines and the error/stderr lines are kept in memory. Never replays or buffers the whole output."""

    def __init__(self, raw_mb):
        self.cap, self.buf, self.n, self.size, self.h = raw_mb * 1024 * 1024, [b"", b""], 0, 0, hashlib.sha256()
        self.head, self.tail = [], collections.deque(maxlen=TAIL)
        self.err = [[], collections.deque(maxlen=KEEP_ERR), 0]  # stdout error lines: first, last, count
        self.se = [[], collections.deque(maxlen=KEEP_ERR), 0]   # stderr lines
        self.f = self.tmp = None
        try:
            d = os.path.join(A.aar_home(), "raw", "run")
            self.tmp = os.path.join(d, f".stream.{os.getpid()}.tmp")
            A.raw_dir(os.path.join(d, "x"))
            self.f = os.fdopen(os.open(self.tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb")
        except OSError:
            self.f = None

    def line(self, s, b):
        t = b.rstrip(b"\r").decode("utf-8", "replace")
        data = (("[stderr] " if s else "") + t + "\n").encode("utf-8", "replace")
        self.h.update(data)
        self.size += len(data)
        if self.f:
            try:
                if self.size > self.cap:
                    raise OSError("raw cap")
                self.f.write(data)
            except OSError:
                self.drop()
        er = not s and is_err(t)  # evaluated once on the full line: the shown count must use this same verdict
        e = (self.n, s, t if len(t) <= MAXERR else t[:MAXERR] + f"…[+{len(t) - MAXERR} chars]", er)
        self.n += 1
        if e[0] < HEAD:
            self.head.append(e)
        self.tail.append(e)
        k = self.se if s else self.err if er else None
        if k:
            k[2] += 1
            (k[0] if len(k[0]) < KEEP_ERR else k[1]).append(e)

    def feed(self, s, d):
        *ls, self.buf[s] = (self.buf[s] + d).split(b"\n")
        for l in ls:
            self.line(s, l)
        if len(self.buf[s]) > MAXBUF:
            self.line(s, self.buf[s])
            self.buf[s] = b""

    def drop(self):
        if self.f:
            self.f.close()
        self.f = None
        try:
            os.remove(self.tmp)
        except OSError:
            pass

    def finish(self):
        """-> (raw id, stored)"""
        for s in (0, 1):
            if self.buf[s]:
                self.line(s, self.buf[s])
                self.buf[s] = b""
        rid, ok = self.h.hexdigest()[:12], False
        if self.f:
            try:
                self.f.close()
                of = A.raw_limits()
                ok = A.adopt_raw(self.tmp, os.path.join(A.aar_home(), "raw", "run", rid + ".txt"), *of)
            except OSError:
                pass
            self.f = None
        self.drop()
        return rid, ok


class Cap:
    """Captured output: in memory (`chunks`) up to `memcap` bytes, then a Spill. `live` = pass through as it arrives (--raw), keep nothing."""

    def __init__(self, memcap, raw_mb, live=False):
        self.chunks, self.mem, self.total, self.spill, self.memcap, self.raw_mb, self.live = [], 0, 0, None, memcap, raw_mb, live

    def add(self, s, d):
        self.total += len(d)
        if self.live:
            replay([(s, d)])
        elif self.spill:
            self.spill.feed(s, d)
        else:
            self.chunks.append((s, d))
            self.mem += len(d)
            if self.mem > self.memcap:
                self.spill = Spill(self.raw_mb)
                for c in self.chunks:
                    self.spill.feed(*c)
                self.chunks = None


def capture(cmd, cap):
    """exit code; the output goes into `cap` in arrival order (stream 0 = stdout, 1 = stderr).
    The command stays in OUR process group (a group SIGKILL from the parent reaches it); SIGTERM/SIGHUP that only the wrapper receives are
    forwarded to the command's pid; SIGINT is not (the terminal already delivers it to the whole group)."""
    try:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except FileNotFoundError:
        print(f"aar run: command not found: {cmd[0]}", file=sys.stderr)
        return 127
    except OSError as e:
        print(f"aar run: cannot execute {cmd[0]}: {e}", file=sys.stderr)
        return 126
    old = {}
    def forward(sg, _frame):
        try:
            os.kill(p.pid, sg)
        except OSError:
            pass

    for n in ("SIGTERM", "SIGHUP"):
        sg = getattr(signal, n, None)
        try:
            old[sg] = signal.signal(sg, forward)
        except (ValueError, TypeError, OSError):
            pass
    sel = selectors.DefaultSelector()
    try:
        sel.register(p.stdout, selectors.EVENT_READ, 0)
        sel.register(p.stderr, selectors.EVENT_READ, 1)
        while sel.get_map():
            ev = sel.select(0.1)
            if not ev and p.poll() is not None:
                break  # command gone and nothing pending: a daemonized grandchild may still hold the pipe, do not wait for it
            for key, _ in ev:
                d = os.read(key.fileobj.fileno(), 65536)
                if d:
                    cap.add(key.data, d)
                else:
                    sel.unregister(key.fileobj)
        for key in list(sel.get_map().values()):  # bytes written just before exit can still sit in the pipes: drain, never block
            fd = key.fileobj.fileno()
            while select.select([fd], [], [], 0)[0]:
                d = os.read(fd, 65536)
                if not d:
                    break
                cap.add(key.data, d)
        rc = p.wait()
    except KeyboardInterrupt:  # SIGINT to the wrapper alone (a terminal Ctrl-C also reaches the child directly): never orphan the command
        rc = 130
        for sg, wait in ((None, 0.5), (signal.SIGTERM, 2), (signal.SIGKILL, 5)):  # grace for a child that got the SIGINT itself
            if sg:
                try:
                    p.send_signal(sg)
                except OSError:
                    pass
            try:
                p.wait(wait)
                break
            except subprocess.TimeoutExpired:
                pass
    finally:
        for sg, h in old.items():
            signal.signal(sg, h)
        p.stdout.close()
        p.stderr.close()
    return 128 - rc if rc < 0 else rc


def to_lines(chunks):
    bufs, out = [b"", b""], []
    for s, d in chunks:
        *ls, bufs[s] = (bufs[s] + d).split(b"\n")
        out += [(s, l) for l in ls]
    out += [(s, b) for s, b in enumerate(bufs) if b]
    return [(s, l.rstrip(b"\r").decode("utf-8", "replace")) for s, l in out]


def replay(chunks):
    for s, d in chunks:
        try:
            f = sys.stderr if s else sys.stdout
            f.flush()
            f.buffer.write(d)
            f.buffer.flush()
        except BrokenPipeError:
            return


# ---- compaction ----
def _show(s, text, limit, n):
    """(display line, chars cut from it)."""
    cut = max(0, len(text) - limit)
    t = text if not cut else text[:limit] + f"…[+{cut} chars]"
    return ("[stderr] " if s else "") + t + (f"  [x{n}]" if n > 1 else ""), cut


def units(lines):
    """Consecutive identical (stream, text) lines collapsed: [stream, text, count]."""
    out = []
    for s, t in lines:
        if out and out[-1][0] == s and out[-1][1] == t:
            out[-1][2] += 1
        else:
            out.append([s, t, 1])
    return out


def budget_body(budget):
    return budget - FOOT if budget >= 600 else budget // 2


def compact(lines, budget):
    """-> (text, omitted lines, collapsed repeats, overflow note, chars cut from long lines, (stderr lines, shown)). Never drops an
    error line silently: if they do not fit, the note says how many were shown of how many. When everything fits, nothing is cut."""
    us = units(lines)
    n = len(us)
    err = [is_err(t) for _, t, _ in us]
    body_budget = budget_body(budget)
    full = [_show(s, t, 1 << 60, c)[0] for s, t, c in us]
    fits = sum(len(x.encode()) + 1 for x in full) <= body_budget
    sh = full if fits else [_show(s, t, MAXERR if err[i] else MAXLINE, c) for i, (s, t, c) in enumerate(us)]
    shown, cuts = (full, [0] * n) if fits else ([x[0] for x in sh], [x[1] for x in sh])
    cost = [len(x.encode()) + 1 for x in shown]
    kept, run = (set(range(n)) if fits else set()), GAP  # at least one omission marker is usually needed

    def add(i):  # pessimistic cost (isolated line = line + marker); accept if it fits
        nonlocal run
        if not 0 <= i < n:
            return False
        extra = cost[i] + (0 if (i - 1 in kept or i + 1 in kept) else GAP)
        if i in kept or run + extra > body_budget:
            return i in kept
        kept.add(i)
        run += extra
        return True

    se = [i for i in range(n) if us[i][0] == 1]  # stderr is kept within the budget; overflow counted in the footer (first/last up to half the body budget), then error lines
    spent = 0
    for i in [x for pair in zip(se, reversed(se)) for x in pair][:len(se)]:
        c = cost[i] + GAP
        if spent + c <= body_budget // 2 or not spent:
            spent += c
            add(i)
    perr = [i for i in range(n) if err[i] and us[i][0] == 0]
    order = [x for pair in zip(perr, reversed(perr)) for x in pair][:len(perr)]  # alternate first/last so both ends survive an overflow
    for i in order:
        add(i)
    e_shown, e_all = sum(us[i][2] for i in perr if i in kept), sum(us[i][2] for i in perr)
    for i in range(n):
        if not err[i] and SUM.search(us[i][1][:2000]):
            add(i)
    h = t = True  # each side stops at its first line that does not fit (keeps head/tail contiguous)
    for k in range(max(HEAD, TAIL)):
        h = h and k < HEAD and add(k)
        t = t and k < TAIL and add(n - 1 - k)
    out, prev = [], -1
    for i in sorted(kept):
        if i > prev + 1:
            out.append(f"[… {sum(u[2] for u in us[prev + 1:i])} lines omitted]")
        out.append(shown[i])
        prev = i
    if prev < n - 1:
        out.append(f"[… {sum(u[2] for u in us[prev + 1:])} lines omitted]")
    omitted = sum(us[i][2] for i in range(n) if i not in kept)
    collapsed = sum(us[i][2] - 1 for i in kept)
    note = "" if e_shown == e_all else f"ERROR LINES EXCEED BUDGET: showing {e_shown} of {e_all} error lines (first and last first); read the rest with `aar raw show` --grep"
    return "\n".join(out), omitted, collapsed, note, sum(cuts[i] for i in kept), (sum(us[i][2] for i in se), sum(us[i][2] for i in se if i in kept))


def build(chunks, budget, rc, total):
    """Compacted text for an over-budget run. None when the raw copy cannot be stored and the output is small (<= FALLBACK_MAX:
    the caller replays it verbatim); larger output is compacted anyway and the footer says "raw not stored"."""
    lines = to_lines(chunks)
    transcript = "\n".join(("[stderr] " if s else "") + t for s, t in lines) + "\n"
    rid = hashlib.sha256(transcript.encode("utf-8", "replace")).hexdigest()[:12]
    stored = A.save_raw(os.path.join(A.aar_home(), "raw", "run", rid + ".txt"), transcript)
    if not stored and total <= FALLBACK_MAX:
        return None
    jfmt, text = "", "\n".join(t for s, t in lines if s == 0)
    if text.lstrip()[:1] in ("[", "{"):  # stdout is JSON: re-serialize it (stderr lines follow, tagged)
        import serialize
        cfg = A.load_config()[0].get("serialization", {})
        fmt, out, _ = serialize.select(text, min_rows=cfg.get("toon_min_rows", 6), toon=cfg.get("toon", True))
        new = [(0, x) for x in out.split("\n")] + [(1, t) for s, t in lines if s == 1]
        bb = budget_body(budget)
        if fmt != "raw" and sum(len(t.encode()) + 1 + 9 * s for s, t in new) <= bb:  # only when it fits whole: a cut JSON line is useless
            lines, jfmt = new, fmt
        elif fmt == "toon":  # pure tabular TOON too big: whole first/last rows, count kept in the header (a lossy VIEW)
            ol = out.rstrip("\n").split("\n")
            m = re.match(r"^\[(\d+)\]\{.*\}:$", ol[1]) if len(ol) > 2 else None
            rows = ol[2:]
            if m and int(m.group(1)) == len(rows) and all(r.startswith("  ") for r in rows):
                err = [(1, t) for s, t in lines if s == 1]
                avail = bb - sum(len(x.encode()) + 1 for x in ol[:2]) - sum(len(t.encode()) + 10 for _, t in err) - 160  # 160: marker
                n, lo, hi, used = len(rows), 0, len(rows), 0
                go = [True, True]  # each side stops at its first row that does not fit
                while lo < hi and any(go):
                    for side in (0, 1):
                        c = len(rows[lo if side == 0 else hi - 1].encode()) + 1
                        if go[side] and lo < hi and used + c <= avail:
                            used += c
                            lo, hi = (lo + 1, hi) if side == 0 else (lo, hi - 1)
                        else:
                            go[side] = False
                if 0 < lo < n and (lo + n - hi) >= 2:
                    mark = f"… rows {lo + 1}-{hi} of {n} omitted" + (f" (aar raw show {rid})" if stored else "") + " …"
                    lines = [(0, x) for x in ol[:2] + rows[:lo]] + [(0, mark)] + [(0, x) for x in rows[hi:]] + err
                    jfmt = f"toon (rows {lo + n - hi} of {n} shown; view, not lossless)"
    box = {}
    body, box["om"], box["co"], note, box["cut"], box["se"] = compact(lines, budget)
    return _finish(body, note, box, jfmt, rid, stored, rc, total, budget)


def footer(y, box, jfmt, rid, stored, rc, total):
    n, k = box["se"]
    sn = (f", stderr: {n} lines ({k} shown)" + (f"; {n - k} stderr lines omitted" + (f", get them with: aar raw show {rid} --grep '^\\[stderr\\]'" if stored else "") if k < n else "")) if n else ""
    return (f"[aar run: exit={rc}, {total}→{y} bytes, omitted {box['om']} lines" + (f", collapsed {box['co']} repeats" if box["co"] else "")
            + (f", cut {box['cut']} chars from long lines" if box["cut"] else "") + (f", stdout as {jfmt}" if jfmt else "") + sn
            + (f", raw: aar raw show {rid}]" if stored else ", raw not stored]"))


def _finish(body, note, box, jfmt, rid, stored, rc, total, budget):
    if not stored:
        note = (note.replace("; read the rest with `aar raw show` --grep", "") + "\n" if note else "") + \
            "raw copy not stored (output over the raw size cap or the raw directory is not writable): omitted lines cannot be recovered"
    y = 0
    for _ in range(3):  # the footer length depends on the digits of y
        out = (body + "\n" if body else "") + footer(y, box, jfmt, rid, stored, rc, total) + "\n" + (note.strip("\n") + "\n" if note else "")
        y = len(out.encode())
    return out, rid


def alternate(xs):
    """first, last, second, second to last... (both ends survive an overflow)"""
    return [x for pair in zip(xs, reversed(xs)) for x in pair][:len(xs)]


def build_sparse(sp, budget, rc, total):
    """Compacted text for output that was streamed (never fully in memory): exact line counts, first/last lines, stderr and error
    lines (first/last KEEP_ERR of each). The raw copy is the only way to see the rest, and it may not exist (footer says so)."""
    rid, stored = sp.finish()
    bb = budget_body(budget)
    kept, run = {}, GAP

    def add(e):
        nonlocal run
        extra = len(e[2].encode()) + 10 * e[1] + (0 if (e[0] - 1 in kept or e[0] + 1 in kept) else GAP)
        if e[0] in kept or run + extra > bb:
            return e[0] in kept
        kept[e[0]] = e
        run += extra
        return True

    se, err = sp.se[0] + list(sp.se[1]), sp.err[0] + list(sp.err[1])
    spent = 0
    for e in alternate(se):  # stderr first (up to half the body budget), then error lines, then the ends
        c = len(e[2].encode()) + 10 + GAP
        if spent + c <= bb // 2 or not spent:
            spent += c
            add(e)
    for e in alternate(err):
        add(e)
    hd, tl = list(sp.head), list(sp.tail)
    h = t = True
    for k in range(max(HEAD, TAIL)):
        h = h and k < min(HEAD, len(hd)) and add(hd[k])
        t = t and k < min(TAIL, len(tl)) and add(tl[-1 - k])
    out, prev = [], -1
    for i in sorted(kept):
        if i > prev + 1:
            out.append(f"[… {i - prev - 1} lines omitted]")
        out.append(("[stderr] " if kept[i][1] else "") + kept[i][2])
        prev = i
    if prev < sp.n - 1:
        out.append(f"[… {sp.n - 1 - prev} lines omitted]")
    e_all, e_shown = sp.err[2], sum(1 for i in kept if kept[i][3])
    note = "" if e_shown >= e_all else f"ERROR LINES EXCEED BUDGET: showing {e_shown} of {e_all} error lines (first and last first); read the rest with `aar raw show` --grep"
    box = {"om": sp.n - len(kept), "co": 0, "cut": 0, "se": (sp.se[2], sum(1 for i in kept if kept[i][1]))}
    return _finish("\n".join(out), note, box, "", rid, stored, rc, total, budget)


# ---- CLI: aar run ----
def parse(argv):
    budget, raw, i = None, False, 0
    while i < len(argv):
        a = argv[i]
        if a == "--":
            return budget, raw, argv[i + 1:]
        if a == "--raw":
            raw = True
        elif a in ("--budget", "-c") and i + 1 < len(argv):
            if a == "-c":  # options may follow the string; after `--` or the first non-option the rest are the shell's $0, $1...
                sub, j = [], i + 2
                while j < len(argv):
                    x = argv[j]
                    if x == "--":
                        sub = argv[j + 1:]
                        break
                    if x == "--raw":
                        raw = True
                    elif x == "--budget" and j + 1 < len(argv):
                        budget, j = argv[j + 1], j + 1
                    elif x.startswith("--budget="):
                        budget = x.split("=", 1)[1]
                    elif x.startswith("-") and not x[1:].isdigit():
                        raise ValueError(f"unknown option {x}")
                    else:
                        sub = argv[j:]
                        break
                    j += 1
                return budget, raw, ["bash", "-c", argv[i + 1]] + sub
            budget, i = argv[i + 1], i + 1
        elif a.startswith("--budget="):
            budget = a.split("=", 1)[1]
        elif a.startswith("-") and not a[1:].isdigit():
            raise ValueError(f"unknown option {a}")
        else:
            return budget, raw, argv[i:]
        i += 1
    return budget, raw, []


def main(argv):
    if not A.load_config()[0].get("run", {}).get("enabled"):  # opt-in: deny/ask rules do not reach commands wrapped by `aar run`
        print("aar run is disabled (opt-in): enable it with `aar config set run.enabled true` after reading the Bash permission-rule note in SECURITY.md. `aar raw show` still works.", file=sys.stderr)
        return 2
    try:
        budget, raw, cmd = parse(argv)
        budget = int(budget) if budget is not None else A.load_config()[0].get("run", {}).get("budget", 8000)
        if budget < 200 or not cmd:
            raise ValueError("a command is required and --budget must be >= 200")
    except ValueError as e:
        print(f"aar run: {e}\nusage: aar run [--budget BYTES] [--raw] -- CMD ARGS...   |   aar run -c 'shell string'", file=sys.stderr)
        return 2
    if cmd[0] == "bash":
        import shutil
        if not shutil.which("bash"):
            cmd[0] = "sh"
    raw_mb = A.raw_limits()[0]
    cap = Cap(max(budget, min(4 * raw_mb << 20, MEM_MAX)), raw_mb, live=raw)
    rc = capture(cmd, cap)
    total = cap.total
    if raw or total <= budget:
        if not raw:
            replay(cap.chunks)
        if raw and total > budget:
            A.eff_bump("run", eligible=1)
        return rc
    c = {"eligible": 1}
    res = None
    try:
        res = build_sparse(cap.spill, budget, rc, total) if cap.spill else build(cap.chunks, budget, rc, total)
    except Exception:  # fail-open: the model gets the original output (streamed output: its tail only)
        c["errors"] = 1
        if cap.spill:
            res = (f"[aar run: exit={rc}, {total} bytes; summary failed, last lines follow]\n" + "\n".join(e[2] for e in cap.spill.tail) + "\n", "")
    if res is None:
        c["fallback"] = 1
        replay(cap.chunks)
    else:
        text, _ = res
        c.update(applied=1, bytes_in=total, bytes_out=len(text.encode()))
        try:  # bytes: a narrow stdout encoding (PYTHONIOENCODING, odd locale) must never swallow the output
            sys.stdout.flush()
            sys.stdout.buffer.write(text.encode("utf-8", "replace"))
            sys.stdout.buffer.flush()
        except BrokenPipeError:
            pass
    A.eff_bump("run", **c)
    return rc


# ---- CLI: aar raw show ----
def find_raw(rid):
    root = os.path.realpath(os.path.join(A.aar_home(), "raw"))
    hits = sorted({os.path.realpath(p) for p in glob.glob(os.path.join(glob.escape(root), "*", rid + "*.txt"))})
    return [p for p in hits if p.startswith(root + os.sep)]


def raw_main(argv):
    import argparse
    ap = argparse.ArgumentParser(prog="aar raw", description="Recover the unfiltered output saved by `aar run` or the output filter "
                                 "(the stored copy is the decoded transcript: invalid UTF-8 -> U+FFFD, stderr lines prefixed `[stderr] `).")
    ap.add_argument("sub", choices=("show",))
    ap.add_argument("id")
    ap.add_argument("--lines", metavar="A-B", help="1-based inclusive range, e.g. 100-140, 100- or -40")
    ap.add_argument("--grep", metavar="PAT", help="print only matching lines, as N:line (Python regex)")
    a = ap.parse_args(argv)
    if not RAWID.match(a.id):
        print("aar raw: invalid id (6-64 lowercase hex characters)", file=sys.stderr)
        return 2
    lo, hi = 1, None
    if a.lines:
        m = re.fullmatch(r"(\d*)-(\d*)", a.lines) or re.fullmatch(r"(\d+)()", a.lines)
        if not m:
            print("aar raw: --lines must look like A-B", file=sys.stderr)
            return 2
        lo, hi = (int(m.group(1) or 1), int(m.group(2)) if m.group(2) else None) if "-" in a.lines else (int(m.group(1)),) * 2
    try:
        pat = re.compile(a.grep) if a.grep else None
    except re.error as e:
        print(f"aar raw: bad --grep pattern: {e}", file=sys.stderr)
        return 2
    hits = find_raw(a.id)
    if len(hits) != 1:
        print("aar raw: " + ("ambiguous id, give more characters" if hits else "not found (expired, purged or never saved)"), file=sys.stderr)
        return 2 if hits else 1
    try:
        with open(hits[0], encoding="utf-8", errors="replace", newline="") as f:
            ls = f.read().split("\n")  # only \n separates lines (splitlines() would also cut at \f, \v, U+2028...): numbers match footer and --lines
        if ls and ls[-1] == "":
            ls.pop()
    except OSError as e:
        print(f"aar raw: {e}", file=sys.stderr)
        return 1
    try:
        for n, l in enumerate(ls, 1):
            if n < lo or (hi is not None and n > hi):
                continue
            if pat is None:
                print(l)
            elif pat.search(l):
                print(f"{n}:{l}")
    except BrokenPipeError:
        pass
    mech = "run" if os.path.basename(os.path.dirname(hits[0])) == "run" else "output_filter"
    A.eff_bump(mech, once=os.path.basename(hits[0]), recovered=1)  # one recovery per stored copy, however often it is shown
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
