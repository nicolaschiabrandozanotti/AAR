#!/usr/bin/env python3
"""Adaptive serialization: raw | minified JSON | TOON (minimal subset of toonformat.dev, comma delimiter, 2-space indent).
`select` picks the smallest format that is PROVEN lossless: every TOON output is decoded and compared with the original under a
strict type-aware equality; any doubt falls back to minified JSON (exact number text, no duplicate keys, no NaN) and then to raw.
CLI: `aar fmt [--format auto|json|toon|raw] [FILE|-]`. Stdlib only."""
import argparse, json, math, os, re, sys
from decimal import Decimal

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

NUM = re.compile(r"-?[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?\Z")  # ASCII digits only; \Z not $ (which accepts a trailing newline)
KEY = re.compile(r"[A-Za-z_][A-Za-z0-9_.]*\Z")
HDR = re.compile(r"\[(\d+)\](?:\{(.*)\})?:\s?(.*)$")
ESC = {"\\": "\\\\", '"': '\\"', "\n": "\\n", "\r": "\\r", "\t": "\\t"}
UNESC = {"\\": "\\", '"': '"', "n": "\n", "r": "\r", "t": "\t"}


def q(s):
    return '"' + re.sub(r'[\\"\n\r\t]', lambda m: ESC[m.group()], s) + '"'


def tstr(s):
    if any(ord(c) < 32 and c not in "\n\r\t" or ord(c) == 127 for c in s):
        raise ValueError("control character outside the subset")
    if s == "" or s != s.strip() or s in ("true", "false", "null") or NUM.match(s) or re.match(r"0[0-9]+\Z", s) or s[0] in "-#" or re.match(r"\+[0-9]", s) or re.search(r'[,:"\\\[\]{}\n\r\t]', s):
        return q(s)
    return s


FLOAT_GATE = {"on": False}


def tnum(f):
    if isinstance(f, float) and (math.isnan(f) or math.isinf(f)):
        return "null"
    t = repr(f)
    if "e" in t or "E" in t:
        t = format(Decimal(t), "f")
    if FLOAT_GATE["on"]:  # exact mode (used by select): keep the float form so decoding gives a float again
        return t if isinstance(f, int) or "." in t else t + ".0"
    return "0" if t in ("-0", "-0.0") else (t[:-2] if t.endswith(".0") else t)


def tscalar(v):
    return "null" if v is None else "true" if v is True else "false" if v is False else tnum(v) if isinstance(v, (int, float)) else tstr(v)


def tkey(k):
    return k if KEY.match(k) else q(k)


def prim(v):
    return not isinstance(v, (dict, list))


def t_obj(d, ind):
    out = []
    for k, v in d.items():
        pad = " " * ind
        if isinstance(v, dict):
            out += [pad + tkey(k) + ":"] + t_obj(v, ind + 2)
        elif isinstance(v, list):
            out += t_arr(tkey(k), v, ind)
        else:
            out.append("%s%s: %s" % (pad, tkey(k), tscalar(v)))
    return out


def t_arr(ks, a, ind, tab=True):
    pad, head = " " * ind, ks + "[%d]" % len(a)
    if not a:
        return [pad + (ks + ": " if ks else "") + "[]"]
    if all(prim(x) for x in a):
        return ["%s%s: %s" % (pad, head, ",".join(tscalar(x) for x in a))]
    if tab and all(isinstance(x, dict) and x and all(prim(v) for v in x.values()) and list(x) == list(a[0]) for x in a):
        return ["%s%s{%s}:" % (pad, head, ",".join(tkey(k) for k in a[0]))] + [" " * (ind + 2) + ",".join(tscalar(v) for v in x.values()) for x in a]
    out = [pad + head + ":"]
    for x in a:
        if prim(x):
            out.append(" " * (ind + 2) + "- " + tscalar(x))
        elif isinstance(x, dict):
            sub = t_obj(x, ind + 4)
            out += [" " * (ind + 2) + "- " + sub[0][ind + 4:]] + sub[1:] if sub else [" " * (ind + 2) + "-"]
        else:
            sub = [" " * (ind + 2) + "[0]:"] if not x else t_arr("", x, ind + 2, tab=False)  # fixtures: `- [0]:` in item position  # spec 4.x: list form, children one level under the hyphen
            out += [" " * (ind + 2) + "- " + sub[0][ind + 2:]] + sub[1:]
    return out


def toon_enc(d):
    if isinstance(d, dict):
        return "\n".join(t_obj(d, 0)) + "\n"
    if isinstance(d, list):
        return "\n".join(t_arr("", d, 0)) + "\n"
    return tscalar(d) + "\n"


def parse_scalar(s):
    if s.startswith('"'):
        return re.sub(r"\\(.)", lambda m: UNESC[m.group(1)], s[1:-1])
    if s in ("null", "true", "false"):
        return {"null": None, "true": True, "false": False}[s]
    if NUM.match(s) and not re.match(r"-?0[0-9]", s):  # leading zeros are strings (spec 4.x)
        return float(s) if re.search(r"[.eE]", s) else int(s)
    return s


def pv(s):  # `[]` is an empty array only as a field, list-item or root value, not as an inline/row cell
    return [] if s == "[]" else parse_scalar(s)


def split_row(s):
    out, cur, inq, i = [], "", False, 0
    while i < len(s):
        c = s[i]
        if c == "\\" and inq:
            cur, i = cur + s[i:i + 2], i + 2
            continue
        if c == '"':
            inq = not inq
        if c == "," and not inq:
            out.append(cur)
            cur = ""
        else:
            cur += c
        i += 1
    return out + [cur]


def read_key(s):
    """(key, rest) from the start of s, or None when s does not start with `key:` / `key[`."""
    if s.startswith('"'):
        m = re.match(r'"((?:[^"\\]|\\.)*)"', s)
        if not m:
            return None
        k, rest = parse_scalar(m.group(0)), s[m.end():]
    else:
        m = re.match(r"[A-Za-z_][A-Za-z0-9_.]*", s)
        k, rest = (m.group(0), s[m.end():]) if m else ("", s)
    return (k, rest) if rest[:1] == ":" or (rest[:1] == "[" and HDR.match(rest)) else None


def toon_dec(text):
    L = [[len(l) - len(l.lstrip(" ")), l.strip()] for l in text.split("\n") if l.strip()]

    def arr(rest, ind, i):  # rest starts at "[N]..."; returns (list, next line index)
        m = HDR.match(rest)
        n, fields, inline = int(m.group(1)), m.group(2), m.group(3)
        if fields is not None:
            cols = [parse_scalar(c) if c.startswith('"') else c for c in split_row(fields)]
            return [dict(zip(cols, (parse_scalar(c) for c in split_row(L[i + j][1])))) for j in range(n)], i + n
        if inline:
            return [parse_scalar(c) for c in split_row(inline)], i
        out = []
        while len(out) < n:
            item = L[i][1]
            body = item[2:] if item.startswith("- ") else ""
            kr = read_key(body) if body else None
            if body.startswith("[") and HDR.match(body):
                v, i = arr(body, L[i][0] + 2, i + 1)
            elif kr:
                L[i] = [L[i][0] + 2, body]
                v, i = obj(L[i][0], i)
            else:
                v, i = (pv(body) if body else {}), i + 1
            out.append(v)
        return out, i

    def obj(ind, i):
        d = {}
        while i < len(L) and L[i][0] == ind:
            k, rest = read_key(L[i][1])
            if rest.startswith("["):
                d[k], i = arr(rest, ind, i + 1)
            elif rest[1:].strip() == "":
                if i + 1 < len(L) and L[i + 1][0] > ind:
                    d[k], i = obj(L[i + 1][0], i + 1)
                else:
                    d[k], i = {}, i + 1
            else:
                d[k], i = pv(rest[1:].strip()), i + 1
        return d, i

    if not L:
        return None
    if L[0][1].startswith("[") and HDR.match(L[0][1]):
        return arr(L[0][1], 0, 1)[0]
    if read_key(L[0][1]):
        return obj(0, 0)[0]
    return pv(L[0][1])


# ---------- selection ----------
NOTE = ("[aar fmt: TOON. `key[N]{a,b}:` then N rows of comma-separated values; `key[N]: x,y` primitive list; `\"..\"` strings with \\ escapes; "
        "null/true/false/numbers bare]")
def _dupkeys(pairs):
    ks = [k for k, _ in pairs]
    if len(set(ks)) != len(ks):
        raise ValueError("duplicate keys")
    return dict(pairs)


def _nan(c):
    raise ValueError(c)


def _parse_tokens(t):
    toks = []
    v = json.loads(t, parse_float=lambda x: toks.append(x) or float(x), parse_int=lambda x: toks.append(x) or int(x),
                   parse_constant=_nan, object_pairs_hook=_dupkeys)
    return v, toks


def _mini(v):
    return json.dumps(v, separators=(",", ":"), ensure_ascii=False)


def canonical(text):
    """(value, minified text) when `text` is JSON whose number tokens survive a dumps round trip (no 0.10 -> 0.1, 1e999, -0, dup keys, NaN), else None."""
    try:
        v, t1 = _parse_tokens(text)
        m = _mini(v)
        v2, t2 = _parse_tokens(m)
        return (v, m) if strict_eq(v, v2) and t1 == t2 else None
    except (ValueError, RecursionError):
        return None


def minified(so):
    """Minified JSON text only if it is exact AND strictly smaller than `so` (used by the hook output filter)."""
    c = canonical(so)
    return c[1] if c and len(c[1].encode()) < len(so.encode()) else None


def strict_eq(a, b):
    """Equality that tells int/float/bool/None apart, compares float text (repr: -0.0, precision) and key order."""
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return list(a) == list(b) and all(strict_eq(a[k], b[k]) for k in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(strict_eq(x, y) for x, y in zip(a, b))
    return repr(a) == repr(b) if isinstance(a, float) else a == b


def _flat_uniform(rows):
    return (isinstance(rows, list) and rows and all(isinstance(x, dict) and x and all(prim(v) for v in x.values()) and list(x) == list(rows[0]) for x in rows))


def _toon_shape(v, min_rows):
    """True for a uniform array of flat records (top level, or the only non-scalar value of a top-level object)."""
    if _flat_uniform(v):
        return len(v) >= min_rows
    if isinstance(v, dict):
        arrs = [x for x in v.values() if not prim(x)]
        return len(arrs) == 1 and all(prim(x) or x is arrs[0] for x in v.values()) and _flat_uniform(arrs[0]) and len(arrs[0]) >= min_rows
    return False


def toon_verified(v):
    """TOON text for v (exact float form) iff decoding it gives back a strictly equal value, else None."""
    FLOAT_GATE["on"] = True
    try:
        t = toon_enc(v)
        t.encode("utf-8")
        return t if strict_eq(toon_dec(t), v) else None
    except Exception:  # any encoder/decoder doubt means "do not use TOON"
        return None
    finally:
        FLOAT_GATE["on"] = False


def select(text_or_obj, min_rows=6, toon=True, force=None):
    """-> (fmt, out_text, info). fmt in raw|json-min|toon. force in (None, 'json', 'toon', 'raw'): 'toon' skips the row/saving thresholds
    (verification stays). info: reason, bytes_in, bytes_out, attempted_toon, rows."""
    isstr = isinstance(text_or_obj, str)
    raw = text_or_obj if isstr else None
    info = {"reason": "", "attempted_toon": False}
    if isstr:
        info["bytes_in"] = len(raw.encode("utf-8", "replace"))

    def done(fmt, out, why):
        info.update(reason=why, bytes_out=len(out.encode("utf-8", "replace")))
        if not isstr:
            info["bytes_in"] = info["bytes_out"]
        return fmt, out, info

    if force == "raw":
        return done("raw", raw if isstr else str(text_or_obj), "forced raw")
    if isstr:
        c = canonical(raw)
        if c is None:
            return done("raw", raw, "not exact JSON (invalid, duplicate keys, NaN or number text would change)")
        v, m = c
        info["json"] = True
    else:
        try:
            v, m = text_or_obj, _mini(text_or_obj)
            if not strict_eq(json.loads(m), v):
                raise ValueError
        except (ValueError, TypeError, RecursionError):
            return done("raw", str(text_or_obj), "object does not round-trip through JSON")
    if force != "json" and toon and (force == "toon" or _toon_shape(v, min_rows)):
        info["attempted_toon"] = True
        t = toon_verified(v)
        if t is None:
            info["toon_failed"] = True
        else:
            out = NOTE + "\n" + t
            if force == "toon" or len(out.encode()) <= 0.9 * len(m.encode()):
                info["rows"] = len(v) if isinstance(v, list) else max(len(x) for x in v.values() if isinstance(x, list))
                return done("toon", out, "uniform flat records, verified round trip")
    if isstr and len(m.encode()) >= len(raw.encode()):
        return done("raw", raw, "already minimal")
    return done("json-min", m, "TOON not applicable" if not info["attempted_toon"] else "TOON failed or saved <10%")


# ---------- CLI ----------
def main(argv=None):
    ap = argparse.ArgumentParser(prog="aar fmt", description="Re-serialize JSON as the smallest lossless format (TOON / minified JSON / raw).")
    ap.add_argument("--format", choices=("auto", "json", "toon", "raw"), default="auto")
    ap.add_argument("--info", action="store_true", help="print the decision to stderr")
    ap.add_argument("file", nargs="?", default="-")
    a = ap.parse_args(argv)
    try:
        if a.file == "-":
            data = sys.stdin.buffer.read()
        else:
            with open(a.file, "rb") as f:
                data = f.read()
    except OSError as e:
        print(f"aar fmt: {e}", file=sys.stderr)
        return 2
    import aarlib as A
    cfg = A.load_config()[0].get("serialization", {})
    try:
        text = data.decode("utf-8")  # strict: replacement characters would silently alter the data
        fmt, out, info = select(text, min_rows=cfg.get("toon_min_rows", 6), toon=cfg.get("toon", True), force=None if a.format == "auto" else a.format)
    except UnicodeDecodeError:
        fmt, out, info = "raw", None, {"reason": "input is not valid UTF-8", "bytes_in": len(data), "bytes_out": len(data)}
    except Exception as e:  # never lose the input
        A.eff_bump("fmt", eligible=1, fallback=1, errors=1)
        print(f"aar fmt: {e}; passing input through", file=sys.stderr)
        fmt, out, info = "raw", None, {"reason": str(e), "bytes_in": len(data), "bytes_out": len(data)}
    ok = fmt != "raw"
    A.eff_bump("fmt", eligible=int(bool(info.get("json"))), applied=int(ok), fallback=int(bool(info.get("toon_failed"))),
               bytes_in=info.get("bytes_in", 0) if ok else 0, bytes_out=info.get("bytes_out", 0) if ok else 0)
    # --format json succeeds on exact JSON even when it is already minimal (passthrough); --format toon needs an actual TOON result
    refused = (a.format == "toon" and fmt != "toon") or (a.format == "json" and not info.get("json"))
    if refused:
        print(f"aar fmt: cannot produce --format {a.format}: {info['reason']}; passing input through", file=sys.stderr)
    try:
        sys.stdout.flush()
        sys.stdout.buffer.write(data if fmt == "raw" else (out if out.endswith("\n") else out + "\n").encode("utf-8"))  # raw: the input bytes, untouched
        sys.stdout.buffer.flush()
    except BrokenPipeError:
        pass
    if refused:
        return 1
    if a.info:
        print(f"[aar fmt: {fmt}, {info['bytes_in']}->{info['bytes_out']} bytes, {info['reason']}]", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
