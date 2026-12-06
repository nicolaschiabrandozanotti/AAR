#!/usr/bin/env python3
"""Offline serialization benchmark: how many bytes/tokens a tool result costs as pretty JSON, minified JSON, CSV, TSV and TOON,
whether each format round-trips losslessly, and how many rows it takes for a format to repay its one-time explanation.
Synthetic deterministic data only; stdlib only (tiktoken is used only if importable and its encoding loads offline).
TOON here is a MINIMAL SUBSET of toonformat.dev (comma delimiter, 2-space indent, tabular / inline-primitive / list arrays,
quoting rules); it is not a conformance-tested implementation."""
import argparse, csv, io, json, math, os, random, re, sys
from collections import Counter
from decimal import Decimal

NAMES = ["Ana", "Ñandú", "José", "日本語", "Zoë", "O'Brien", "Müller, Jr.", 'Quote "Q"', "plain", "Łukasz"]
NOTES = ["a, b", 'say "hi"', "tab\there", "line1\nline2", "", " padded ", "123", "null", "x: y", "- dash", "ok", "emoji \U0001F600", "back\\slash", "007"]


# ---------- datasets (all deterministic; n = number of rows/items) ----------
def sql_rows(n):
    r = random.Random(1)
    return [{"id": i, "name": NAMES[i % len(NAMES)], "balance": "%d.%02d" % (r.randint(0, 9999), r.randint(0, 99)), "ratio": round(r.random() * 10, 3),
             "qty": None if i % 7 == 3 else r.randint(0, 500), "active": i % 3 != 0, "note": NOTES[i % len(NOTES)]} for i in range(1, n + 1)]


def mcp_nested(n):
    r = random.Random(2)
    return {"result": {"items": [{"id": "itm_%04d" % i, "title": "Item %d: %s" % (i, NAMES[i % len(NAMES)]),
                                  "attributes": {"owner": NAMES[(i * 3) % len(NAMES)], "labels": ["l%d" % (i % 4), "l%d" % (i % 5)], "score": round(r.random(), 4), "archived": i % 9 == 0},
                                  "links": {"self": "https://example.test/items/%d" % i}} for i in range(1, n + 1)],
                       "next_cursor": None, "total": n}}


def git_log(n):
    r = random.Random(3)
    subj = ["fix: handle empty input", "Add retry to client", "docs: update README", "Refactor loop guard", "Bump version, add changelog"]
    return [{"hash": "%012x" % r.getrandbits(48), "author": NAMES[i % len(NAMES)], "date": "2026-01-%02dT%02d:%02d:00Z" % (1 + i % 28, i % 24, i % 60),
             "subject": subj[i % len(subj)], "files": r.randint(1, 20), "insertions": r.randint(0, 300), "deletions": r.randint(0, 200)} for i in range(n)]


def test_results(n):
    r = random.Random(4)
    tests = []
    for i in range(1, n + 1):
        failed = i % 5 == 0
        tests.append({"name": "test_case_%03d" % i, "status": "failed" if failed else "passed", "duration_ms": r.randint(1, 900),
                      "failures": [{"message": "AssertionError: expected %d, got %d" % (i, i + 1), "trace": ["tests/test_x.py:%d" % (10 + i), "src/mod.py:%d" % (3 + i)]}] if failed else []})
    return {"suite": "unit", "summary": {"total": n, "failed": sum(t["status"] == "failed" for t in tests)}, "tests": tests}


def logs(n):
    r = random.Random(5)
    out = []
    for i in range(n):
        e = {"ts": "2026-01-01T00:%02d:%02dZ" % (i // 60 % 60, i % 60), "level": ["info", "warn", "error"][i % 3], "msg": NOTES[i % len(NOTES)] or "empty"}
        if i % 2:
            e["user_id"] = r.randint(1, 99)
        if i % 3 == 0:
            e["latency_ms"] = round(r.random() * 100, 2)
        if i % 5 == 0:
            e["error"] = None
        out.append(e)
    return out


DATASETS = {"sql_rows": sql_rows, "mcp_nested": mcp_nested, "git_log": git_log, "test_results": test_results, "logs": logs}


# ---------- formats ----------
def pretty(d):
    return json.dumps(d, indent=2, ensure_ascii=False)


def mini(d):
    return json.dumps(d, separators=(",", ":"), ensure_ascii=False)


def flat_rows(d):
    """Root list of flat dicts (scalar values) -> (columns in first-seen order, rows) else None."""
    if not isinstance(d, list) or not d or not all(isinstance(x, dict) and all(not isinstance(v, (dict, list)) for v in x.values()) for x in d):
        return None
    cols = []
    for x in d:
        cols += [k for k in x if k not in cols]
    return cols, d


def cell(v):
    return "true" if v is True else "false" if v is False else "" if v is None else str(v)


def csv_enc(d):
    fr = flat_rows(d)
    if not fr:
        return None
    b = io.StringIO()
    w = csv.writer(b, lineterminator="\n")
    w.writerow(fr[0])
    for x in fr[1]:
        w.writerow([cell(x.get(c)) if c in x else "" for c in fr[0]])
    return b.getvalue()


def csv_dec(t):
    rows = list(csv.reader(io.StringIO(t)))
    return [dict(zip(rows[0], r)) for r in rows[1:]]


TSV_ESC = {"\\": "\\\\", "\t": "\\t", "\n": "\\n", "\r": "\\r"}


def tsv_cell(v):
    return "\\N" if v is None else re.sub(r"[\\\t\n\r]", lambda m: TSV_ESC[m.group()], cell(v))


def tsv_enc(d):
    fr = flat_rows(d)
    if not fr:
        return None
    return "\n".join(["\t".join(tsv_cell(c) for c in fr[0])] + ["\t".join(tsv_cell(x[c]) if c in x else "" for c in fr[0]) for x in fr[1]]) + "\n"


def tsv_unesc(s):
    return None if s == "\\N" else re.sub(r"\\(.)", lambda m: {"t": "\t", "n": "\n", "r": "\r", "\\": "\\"}.get(m.group(1), m.group(0)), s)


def tsv_dec(t):
    ls = t.split("\n")[:-1]
    cols = ls[0].split("\t")
    return [dict(zip(cols, (tsv_unesc(c) for c in l.split("\t")))) for l in ls[1:]]


# ---- TOON (subset): promoted to the runtime (plugin/runtime/serialize.py); re-exported here ----
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "plugin", "runtime"))
from serialize import (NUM, KEY, ESC, UNESC, q, tstr, tnum, tscalar, tkey, prim, t_obj, t_arr, toon_enc, parse_scalar, split_row, read_key, toon_dec)  # noqa: E402,F401

FORMATS = {"pretty JSON": (pretty, json.loads), "minified JSON": (mini, json.loads), "CSV": (csv_enc, csv_dec), "TSV": (tsv_enc, tsv_dec), "TOON (subset)": (toon_enc, toon_dec)}

# one-time cost of telling the model how to read the format (JSON and CSV are assumed known: 0)
EXPLAIN = {"pretty JSON": "", "minified JSON": "", "CSV": "",
           "TSV": "Data is TSV: first line = column names, then one row per line, cells separated by TAB. Escapes: \\t tab, \\n newline, \\\\ backslash. \\N = null. Every value is text.",
           "TOON (subset)": "Data is TOON: `key: value` lines; nested objects by 2-space indent; `key[N]{a,b}:` then N indented rows of comma-separated values; `key[N]: x,y` primitive list; `- ` list items; strings are quoted when ambiguous; null/true/false/numbers are bare."}


# ---------- measurement ----------
def make_counter():
    try:
        import tiktoken
        enc = tiktoken.get_encoding("o200k_base")
        return (lambda t: len(enc.encode(t))), "[MEASURED o200k proxy, not Claude tokenizer]"
    except Exception:
        return (lambda t: -(-len(t.encode("utf-8")) // 4)), "[ESTIMATE bytes/4]"


def same(a, b):
    if isinstance(a, bool) or isinstance(b, bool):
        return a is b
    return a == b if not isinstance(a, (dict, list)) else False


def losses(a, b):
    c = Counter()
    if isinstance(a, dict) and isinstance(b, dict):
        for k in a.keys() | b.keys():
            if k not in b:
                c["missing_key"] += 1
            elif k not in a:
                c["absent_key_filled" if b[k] in ("", None) else "extra_key"] += 1
            else:
                c.update(losses(a[k], b[k]))
    elif isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            c["length"] += abs(len(a) - len(b))
        for x, y in zip(a, b):
            c.update(losses(x, y))
    elif same(a, b):
        pass
    elif a is None:
        c["null_to_" + ("empty" if b == "" else "other")] += 1
    elif isinstance(a, (dict, list)) or isinstance(b, (dict, list)):
        c["structure"] += 1
    elif isinstance(b, str) and b == cell(a):
        c["type(%s->text)" % type(a).__name__] += 1
    else:
        c["value"] += 1
    return c


def measure(data, count):
    res = {}
    for name, (enc, dec) in FORMATS.items():
        t = enc(data)
        if t is None:
            res[name] = None
            continue
        res[name] = {"bytes": len(t.encode("utf-8")), "tokens": count(t), "explain": count(EXPLAIN[name]) if EXPLAIN[name] else 0, "loss": losses(data, dec(t))}
    return res


def break_even(gen, fmt, count, limit=1000):
    """Smallest n (rows/items) from which fmt, explanation included, stays cheaper than minified JSON; None if never up to `limit`."""
    ns = list(range(1, 60)) + [60, 80, 100, 150, 200, 300, 500, limit]
    enc = FORMATS[fmt][0]
    ex = count(EXPLAIN[fmt]) if EXPLAIN[fmt] else 0
    wins = []
    for n in ns:
        d = gen(n)
        t = enc(d)
        if t is None:
            return "n/a"
        wins.append(count(t) + ex < count(mini(d)))
    for i, n in enumerate(ns):
        if all(wins[i:]):
            return n
    return None


def fmt_loss(c):
    return "lossless" if not c else "LOSSY: " + ", ".join("%s x%d" % kv for kv in sorted(c.items()))


def run(rows=100, out=sys.stdout):
    count, label = make_counter()
    p = lambda s="": print(s, file=out)
    p("Serialization bench: n=%d rows/items per dataset; sizes in UTF-8 bytes [MEASURED]; tokens %s" % (rows, label))
    p("| dataset | format | bytes | tokens | explanation tokens | round-trip | break-even n vs minified JSON |")
    p("|---|---|---:|---:|---:|---|---|")
    for dn, gen in DATASETS.items():
        data = gen(rows)
        m = measure(data, count)
        for fn, r in m.items():
            if r is None:
                p("| %s | %s | n/a | n/a | n/a | not a flat list of rows | n/a |" % (dn, fn))
                continue
            be = "baseline" if fn == "minified JSON" else "-" if EXPLAIN[fn] == "" and fn == "pretty JSON" else break_even(gen, fn, count)
            p("| %s | %s | %d | %d | %d | %s | %s |" % (dn, fn, r["bytes"], r["tokens"], r["explain"], fmt_loss(r["loss"]), "never up to 1000" if be is None else be))
    p()
    p("break-even n = smallest row/item count from which the format, one-time explanation included, stays below minified JSON; 'n/a' = format cannot represent the dataset.")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--rows", type=int, default=100)
    return run(max(1, ap.parse_args(argv).rows))


if __name__ == "__main__":
    sys.exit(main())
