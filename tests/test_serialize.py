"""Adaptive serialization (plugin/runtime/serialize.py): selection rules, strict round trips, fallbacks, `aar fmt`."""
import json, os, subprocess, sys, tempfile, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
RUNTIME = os.path.join(HERE, "..", "plugin", "runtime")
AAR = os.path.join(HERE, "..", "plugin", "bin", "aar")
sys.path.insert(0, RUNTIME)
import serialize as S  # noqa: E402

NASTY = ["a, b", 'say "hi"', "x: y", "back\\slash", "[x]", "{y}", "- dash", "", " pad ", "123", "007", "1e5", "true", "null", "-", "ñandú 日本語 \U0001F600",
         "tab\tin", "line1\nline2", "cr\rx", "k=v", "#hash", "a|b"]


def rows(n=12, **extra):
    return [dict({"id": i, "name": NASTY[i % len(NASTY)], "ok": i % 2 == 0, "n": None if i % 3 == 0 else i * 1.5, "big": 10 ** 20 + i,
                  "tiny": 1e-7, "f": 3.0, "e": 1e22, "k": "user %d" % i}, **extra) for i in range(n)]


def lean(n=12):
    return [{"id": i, "name": "user %d" % i, "ok": i % 2 == 0, "score": i * 1.5, "note": None} for i in range(n)]


def body(out):
    return out.split("\n", 1)[1]


class Select(unittest.TestCase):
    def toon(self, v, **kw):
        fmt, out, info = S.select(json.dumps(v, indent=2, ensure_ascii=False), **{"force": "toon", **kw})
        self.assertEqual(fmt, "toon", info)
        self.assertTrue(out.startswith("[aar fmt: TOON"))
        self.assertTrue(S.strict_eq(S.toon_dec(body(out)), v))
        return out

    def test_round_trip_types_and_escapes(self):
        self.toon(rows())
        self.assertEqual(S.select(json.dumps(lean(), indent=2))[0], "toon")  # natural selection (>= 6 rows, >= 10% saving)
        out = S.select(json.dumps(lean(), indent=2))[1]
        self.assertLess(len(out), len(json.dumps(lean(), separators=(",", ":"))) * 0.9)

    def test_each_nasty_string_alone(self):
        for s in NASTY:
            self.toon([{"id": i, "v": s, "w": "z"} for i in range(8)])

    def test_numbers_keep_type_and_text(self):
        v = [{"i": i, "a": 1, "b": 1.0, "c": 1e-7, "d": 12345678901234567890, "e": 0.1 + 0.2, "f": -0.0, "g": 1e22, "h": True, "z": False} for i in range(8)]
        self.toon(v)

    def test_object_with_single_array_and_scalars(self):
        self.toon({"total": 12, "page": "1", "rows": rows()})

    def test_not_toon(self):
        cases = {"few rows": lean(5), "nested": [{"a": i, "b": {"x": 1}} for i in range(10)], "nested list": [{"a": i, "b": [1]} for i in range(10)],
                 "keys differ": [{"a": 1, "b": 2}] * 5 + [{"a": 1, "c": 2}] + [{"a": 1, "b": 2}] * 5, "key order": [{"a": 1, "b": 2}] * 6 + [{"b": 2, "a": 1}],
                 "scalars": list(range(50)), "empty records": [{}] * 10, "two arrays": {"a": rows(8), "b": rows(8)}, "scalar": 5}
        for name, v in cases.items():
            fmt, out, info = S.select(json.dumps(v, indent=2))
            self.assertNotEqual(fmt, "toon", name)
            if fmt == "json-min":
                self.assertEqual(json.loads(out), v, name)

    def test_min_rows_and_saving_threshold(self):
        v = lean(8)
        self.assertEqual(S.select(json.dumps(v, indent=1), min_rows=9)[0], "json-min")
        self.assertEqual(S.select(json.dumps(v, indent=1), min_rows=8)[0], "toon")
        self.assertEqual(S.select(json.dumps(v, indent=1), toon=False)[0], "json-min")
        # one tiny column: TOON + note cannot be 10% below minified JSON
        fmt, _, info = S.select(json.dumps([{"a": "x"}] * 6))
        self.assertEqual(fmt, "json-min")

    def test_malformed_and_unsafe_json_is_raw(self):
        pad = ",".join(["1"] * 5)
        for t in ["", "not json", '{"a": ', '[1,2', "[1,2]]", '{"a":1,"a":2}', '{"x":NaN}', "[Infinity]", '[0.10, %s]' % pad, "[1e999]", "[-0]", "[1E5]",
                  '[1.00000000000000000001]', "\x00", '{"a":1}\n{"b":2}']:
            fmt, out, _ = S.select(t)
            self.assertEqual((fmt, out), ("raw", t), t)

    def test_already_minimal_is_raw(self):
        t = json.dumps({"a": [1, 2]}, separators=(",", ":"))
        self.assertEqual(S.select(t)[:2], ("raw", t))

    def test_pretty_scalar_structures_become_json_min(self):
        fmt, out, _ = S.select(json.dumps({"a": [1, 2.5, None, True], "é": "ü"}, indent=4, ensure_ascii=False))
        self.assertEqual((fmt, out), ("json-min", '{"a":[1,2.5,null,true],"é":"ü"}'))

    def test_decode_mismatch_falls_back_to_json(self):
        v = rows()
        text = json.dumps(v, indent=2)
        wrong = lambda t: [dict(r, id=str(r["id"])) for r in v]  # type change: int -> str
        with mock.patch.object(S, "toon_dec", wrong):
            fmt, out, info = S.select(text)
        self.assertEqual(fmt, "json-min")
        self.assertTrue(info["toon_failed"])
        self.assertEqual(json.loads(out), v)
        with mock.patch.object(S, "toon_dec", side_effect=ValueError("boom")):
            self.assertEqual(S.select(text)[0], "json-min")
        with mock.patch.object(S, "toon_enc", side_effect=ValueError("boom")):
            self.assertEqual(S.select(text)[0], "json-min")

    def test_lossy_encodings_are_caught(self):
        for bad in (float("nan"), "bell\x07", "lone\ud800"):
            v = [{"a": i, "b": bad} for i in range(10)]
            self.assertIsNone(S.toon_verified(v))
        self.assertIsNone(S.toon_verified([{"a": float("inf")}] * 3))

    def test_strict_eq(self):
        for a, b in [(1, 1.0), (1, True), (0, False), (None, 0), ("1", 1), (0.0, -0.0), ({"a": 1, "b": 2}, {"b": 2, "a": 1}), ([1], (1,)), ({"a": 1}, {"a": 1.0})]:
            self.assertFalse(S.strict_eq(a, b), (a, b))
        self.assertTrue(S.strict_eq({"a": [1, 2.5, None, "é"]}, {"a": [1, 2.5, None, "é"]}))

    def test_object_input(self):
        fmt, out, _ = S.select(lean(10))
        self.assertEqual(fmt, "toon")
        self.assertEqual(S.select({1: 2})[0], "raw")  # int keys come back as str keys: not exact
        self.assertEqual(S.select({(1, 2): 3})[0], "raw")


class Cli(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.env = {**os.environ, "AAR_HOME": self.home}

    def fmt(self, text, *a):
        return subprocess.run([sys.executable, AAR, "fmt", *a], input=text, capture_output=True, text=True, env=self.env)

    def test_auto_toon_json_raw(self):
        v = lean()
        p = self.fmt(json.dumps(v, indent=2))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(S.strict_eq(S.toon_dec(body(p.stdout)), v))
        self.assertEqual(json.loads(self.fmt(json.dumps(v, indent=2), "--format", "json").stdout), v)
        self.assertEqual(self.fmt("not json\n", "--format", "raw").stdout, "not json\n")
        self.assertEqual(self.fmt("not json").stdout.strip(), "not json")

    def fmt_b(self, data, *a):
        return subprocess.run([sys.executable, AAR, "fmt", *a], input=data, capture_output=True, env=self.env)

    def test_json_format_on_minimal_json_succeeds_and_passthrough_is_byte_exact(self):
        for data in (b'{"a":[1,2]}', b'{"a":[1,2]}\n', b"[1,2,3]"):
            p = self.fmt_b(data, "--format", "json")
            self.assertEqual((p.returncode, p.stdout), (0, data), data)
        for data, a in ((b"[1,2\xff", ()), (b"not json  \r\n", ("--format", "raw")), (b"caf\xc3\xa9 no newline", ())):
            p = self.fmt_b(data, *a)
            self.assertEqual((p.returncode, p.stdout), (0, data), data)
        p = self.fmt_b(b'[1,2\xff]', "--format", "json")  # not exact JSON: refused, input still passed through
        self.assertEqual((p.returncode, p.stdout), (1, b'[1,2\xff]'))

    def test_forced_toon_refuses_when_impossible(self):
        p = self.fmt("[1,2", "--format", "toon")
        self.assertEqual(p.returncode, 1)
        self.assertEqual(p.stdout, "[1,2")
        self.assertIn("cannot produce", p.stderr)

    def test_file_argument_and_counters(self):
        f = os.path.join(self.home, "in.json")
        with open(f, "w") as fh:
            json.dump(lean(), fh, indent=2)
        p = self.fmt("", f)
        self.assertEqual(p.returncode, 0, p.stderr)
        with open(os.path.join(self.home, "eff.json")) as fh:
            e = json.load(fh)["fmt"]
        self.assertEqual((e["eligible"], e["applied"]), (1, 1))
        self.assertGreater(e["bytes_in"], e["bytes_out"])
        self.assertEqual(self.fmt("", os.path.join(self.home, "nope")).returncode, 2)

    def test_config_disables_toon(self):
        with open(os.path.join(self.home, "config.json"), "w") as f:
            json.dump({"serialization": {"toon": False}}, f)
        p = self.fmt(json.dumps(lean(), indent=2))
        self.assertEqual(json.loads(p.stdout), lean())


# Fixture tests that fall outside the declared subset (see docs/serialization.md): nested field groups, keyed tabular, \\uXXXX escapes, control chars,
# BOM/NBSP/whitespace tolerance, unquoted keys outside our key pattern, different key order in a tabular array, conservative quoting.
OUT_OF_SUBSET = {
        "decode/arrays-tabular: parses nested field groups into nested objects",
        "decode/arrays-tabular: parses sibling nested field groups by depth-first cell assignment, with a name repeated across levels",
        "decode/arrays-tabular: parses nested field groups recursively without a depth cap",
        "decode/arrays-tabular: parses nested field groups with the pipe delimiter",
        "decode/arrays-tabular: parses quoted subfield names inside nested field groups",
        "decode/arrays-tabular: trims spaces around field names",
        "decode/arrays-tabular: parses an unquoted colon after the active delimiter in a tabular row as data",
        "decode/blank-lines: accepts blank line between header and first entry row",
        "decode/objects: decodes \\uXXXX in quoted key (U+0004 control character)",
        "decode/objects: decodes \\uXXXX in quoted key (case-insensitive hex)",
        "decode/objects: accepts unquoted key outside the encoder key pattern (hyphen)",
        "decode/objects: accepts unquoted keys with a leading digit or spelled like a literal or number as string keys",
        "decode/objects: accepts unquoted values and keys an encoder would quote in strict mode",
        "decode/objects: reads an NBSP before a quote, bracket segment, or nested field group as part of the name",
        "decode/objects: accepts a header key outside the encoder unquoted-key pattern",
        "decode/objects: materializes __proto__ entry key as an ordinary own key",
        "decode/objects: parses a key-value colon with spaces before it and a key-value or header colon with none after it",
        "decode/objects: parses a quoted key followed by spaces before the colon",
        "decode/objects: parses a hyphen-leading line outside a list as a key-value line",
        "decode/objects: keeps keys that differ only in normalization form distinct",
        "decode/objects: parses an empty unquoted key as the empty key",
        "decode/objects: parses a hyphen-leading line off item depth as a key-value line or a tabular row",
        "decode/objects: parses keys whose closed mid-token quote span hides a colon or a bracket segment, or precedes one",
        "decode/primitives: decodes \\uXXXX escape (U+0004)",
        "decode/primitives: decodes \\uXXXX with mixed-case hex digits",
        "decode/whitespace: tolerates spaces around comma, pipe, and tab delimiters in inline arrays",
        "decode/whitespace: tolerates leading and trailing spaces in tabular row values",
        "decode/whitespace: tolerates spaces around delimiters with quoted values",
        "decode/whitespace: keeps a leading NBSP and a trailing tab in unquoted values",
        "decode/whitespace: keeps an NBSP or a tab around a key or field name",
        "decode/whitespace: strips a leading byte-order mark",
        "decode/whitespace: tolerates extra spaces after a list-item hyphen and keeps an NBSP after them",
        "decode/whitespace: keeps a second carriage return before CRLF as content",
        "decode/whitespace: keeps a byte-order mark after the document start as content",
        "decode/whitespace: removes a byte-order mark before a comment line",
        "encode/arrays-objects: uses field order from first object for tabular headers",
        "encode/arrays-objects: encodes a keyed-eligible object in a tabular column as a nested field group",
        "encode/arrays-tabular: collapses a uniform nested object column into a nested field group",
        "encode/arrays-tabular: collapses sibling nested field groups with depth-first row layout",
        "encode/arrays-tabular: collapses nested field groups recursively without a depth cap",
        "encode/arrays-tabular: quotes subfield names inside nested field groups per key encoding",
        "encode/objects: escapes U+0004 control character in key via \\uXXXX",
        "encode/objects: escapes U+001F control character in key via \\uXXXX",
        "encode/objects: keeps strings that only resemble numbers or literals, a leading byte-order mark, or DEL unquoted",
        "encode/primitives: escapes U+0004, U+0008, and U+000C via \\uXXXX and keeps DEL, U+0085, and U+2028 literal in quoted strings",
        "encode/primitives: quotes a root string starting with U+FEFF",
        "encode/whitespace: leaves non-ASCII whitespace unquoted",
}
OOS_FILES = {"delimiters", "objects-keyed", "comments", "validation-errors", "indentation-errors"}


class ToonRegression(unittest.TestCase):
    def rt(self, v):
        self.assertEqual(S.toon_dec(S.toon_enc(v)), v)

    def test_spec_forms(self):
        self.assertEqual(S.toon_enc({"a": []}), "a: []\n")
        self.assertEqual(S.toon_enc([]), "[]\n")
        self.assertEqual(S.toon_enc([[], [1]]), "[2]:\n  - [0]:\n  - [1]: 1\n")
        self.assertEqual(S.toon_enc([[{"x": 1}]]), "[1]:\n  - [1]:\n    - x: 1\n")
        self.assertEqual(S.toon_dec("a: []\nb[0]:\nc[1]: []"), {"a": [], "b": [], "c": ["[]"]})
        for v in ({"a": []}, [], [[], [{"x": 1}]], {"k": ["[]", "#x", "+1", "05", "\u0664\u0662"]}):
            self.rt(v)

    def test_quoting_edges(self):
        self.assertEqual(S.toon_enc({"n": "#x", "p": "+1"}), 'n: "#x"\np: "+1"\n')
        self.assertEqual(S.toon_dec("a: 05\nb: 0.5\nc: -0\nd: \u0664\u0662"), {"a": "05", "b": 0.5, "c": 0, "d": "\u0664\u0662"})
        self.assertEqual(S.toon_enc({"line\n": 1}), '"line\\n": 1\n')
        self.rt({"line\n": 1, "he said \"hi\"": 2, "a b": 3, "1x": 4, "": 5})

    def test_claims(self):
        # round trip: big ints, tiny floats, -0, non-BMP, keys needing quotes are exact via select(); NaN/inf never become TOON
        v = {"big": 2 ** 70, "neg": -(2 ** 63), "tiny": 1e-7, "huge": 1e22, "f": 0.1, "z": -0.0, "emoji": "\U0001F600 \u65e5\u672c", "k y": 1,
             "rows": [{"a": i, "b": float(i) / 7} for i in range(8)]}
        fmt, out = S.select(json.dumps(v))[:2]
        self.assertEqual(S.canonical(out), S.canonical(json.dumps(v)))
        self.assertEqual(S.toon_dec(S.toon_enc({"x": 2 ** 70, "e": "\U0001F600"})), {"x": 2 ** 70, "e": "\U0001F600"})
        for bad in ('{"a": NaN}', '{"a": Infinity}', '{"a": 1, "a": 2}'):
            self.assertNotEqual(S.select(bad)[0], "toon")
        self.assertEqual(S.select("not json {")[0], "raw")


@unittest.skipUnless(os.environ.get("AAR_TOON_SUITE"), "set AAR_TOON_SUITE to a checkout of github.com/toon-format/spec to run the conformance fixtures")
class ToonConformance(unittest.TestCase):
    def test_fixtures(self):
        import glob
        root, fails, passed = os.environ["AAR_TOON_SUITE"], [], 0
        for f in sorted(glob.glob(os.path.join(root, "tests", "fixtures", "*", "*.json"))):
            kind, base = f.split(os.sep)[-2], os.path.basename(f)[:-5]
            with open(f, encoding="utf-8") as fh:
                tests = json.load(fh)["tests"]
            for t in tests:
                if base in OOS_FILES or t.get("options") or t.get("shouldError"):
                    continue
                name = "%s/%s: %s" % (kind, base, t["name"])
                try:
                    got = S.toon_enc(t["input"]).rstrip("\n") if kind == "encode" else S.toon_dec(t["input"])
                    ok = got == t["expected"] and json.dumps(got) == json.dumps(t["expected"]) if kind == "encode" else json.loads(json.dumps(got)) == t["expected"]
                except Exception:
                    ok = False
                if ok:
                    passed += 1
                if ok == (name in OUT_OF_SUBSET):
                    fails.append(name)
        self.assertEqual(fails, [], "in-subset failures (or out-of-subset tests that now pass: update OUT_OF_SUBSET)")
        self.assertGreaterEqual(passed, 240)


if __name__ == "__main__":
    unittest.main()
