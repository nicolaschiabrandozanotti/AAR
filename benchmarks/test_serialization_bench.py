import io, json, os, sys, unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import serialization_bench as S

TRICKY = ["", " ", " lead", "trail ", "true", "false", "null", "123", "-5", "1.5e3", "007", "a,b", "x: y", '"quoted"', "back\\slash", "tab\there", "nl\nx", "cr\rx",
          "- dash", "[x]", "{x}", "ñandú 日本語 \U0001F600", "plain", "a b", "-"]


class Toon(unittest.TestCase):
    def rt(self, v):
        t = S.toon_enc(v)
        self.assertEqual(S.toon_dec(t), v, t)
        return t

    def test_spec_examples(self):
        self.assertEqual(S.toon_enc({"users": [{"id": 1, "name": "Alice"}, {"id": 2, "name": "Bob"}]}), "users[2]{id,name}:\n  1,Alice\n  2,Bob\n")
        self.assertEqual(S.toon_enc({"tags": ["a", "b"], "n": 1, "o": {"k": None, "t": True}}), "tags[2]: a,b\nn: 1\no:\n  k: null\n  t: true\n")
        self.assertEqual(S.toon_enc([1, 2]), "[2]: 1,2\n")

    def test_strings_roundtrip(self):
        for s in TRICKY:
            self.rt({"k": s})
            self.rt({"k": [s, s]})
            self.rt([{"a": s, "b": 1}, {"a": s + "x", "b": 2}])

    def test_quoting_rules(self):
        t = S.toon_enc({"a": "123", "b": "true", "c": "", "d": "x,y", "e": "plain text"})
        self.assertEqual(t, 'a: "123"\nb: "true"\nc: ""\nd: "x,y"\ne: plain text\n')

    def test_scalars_and_numbers(self):
        for v in (0, -3, 12.5, 0.001, 1e21, True, False, None, [], {}, [[]], [{}]):
            self.rt({"v": v}) if v != 1e21 else None
        self.assertEqual(S.toon_enc({"v": 1e21}), "v: 1000000000000000000000\n")
        self.assertEqual(S.toon_enc({"v": float("nan")}), "v: null\n")
        self.assertEqual(S.toon_enc({"v": 3.0}), "v: 3\n")
        self.assertEqual(S.toon_dec("v: -0\n"), {"v": 0})

    def test_nested_and_list_forms(self):
        self.rt({"a": {"b": {"c": [1, {"d": [1, 2], "e": {"f": None}}]}}, "z": []})
        self.rt({"items": [{"x": 1, "y": {"z": [1, 2]}}, {"x": 2, "y": {}}, 5, "s", [1, 2], [[3]]]})
        self.rt([{"a": 1}, {"b": 2}])
        self.rt([[1, 2], [3]])
        self.rt({"k y": 1, "ñ": 2, 'q"': 3})
        self.rt({"rows": [{"a": 1, "b": "x"}, {"a": 2, "b": None}]})

    def test_nonuniform_array_is_not_tabular(self):
        self.assertNotIn("{", S.toon_enc({"r": [{"a": 1}, {"b": 2}]}))

    def test_control_char_outside_subset_is_rejected(self):
        with self.assertRaises(ValueError):
            S.toon_enc({"k": "bell\x07"})


class Flat(unittest.TestCase):
    def test_tsv_escape_roundtrip_and_nulls(self):
        rows = [{"a": s, "b": None} for s in TRICKY if s not in ("",)] + [{"a": "\\N", "b": ""}]
        back = S.tsv_dec(S.tsv_enc(rows))
        self.assertEqual([r["a"] for r in back], [r["a"] for r in rows])
        self.assertEqual([r["b"] for r in back], [r["b"] for r in rows])  # None -> \N -> None, "" stays "", literal \N stays text

    def test_csv_text_roundtrip_but_types_lost(self):
        rows = [{"a": "x,\"y\"\nz", "n": 5, "f": 1.5, "t": True, "z": None}]
        back = S.csv_dec(S.csv_enc(rows))
        self.assertEqual(back[0]["a"], rows[0]["a"])
        c = S.losses(rows, back)
        self.assertEqual((c["type(int->text)"], c["type(float->text)"], c["type(bool->text)"], c["null_to_empty"]), (1, 1, 1, 1))

    def test_nested_data_is_not_tabular(self):
        self.assertIsNone(S.csv_enc({"a": [1]}))
        self.assertIsNone(S.tsv_enc([{"a": {"b": 1}}]))
        self.assertIsNone(S.csv_enc([]))


class Bench(unittest.TestCase):
    def test_datasets_deterministic(self):
        for n, g in S.DATASETS.items():
            self.assertEqual(g(30), g(30), n)
            self.assertNotEqual(S.mini(g(30)), S.mini(g(31)))

    def test_json_formats_lossless_and_toon_lossless_on_all_datasets(self):
        for n, g in S.DATASETS.items():
            for f in ("pretty JSON", "minified JSON", "TOON (subset)"):
                self.assertEqual(S.measure(g(40), lambda t: len(t))[f]["loss"], {}, (n, f))

    def test_tabular_formats_report_exact_loss(self):
        m = S.measure(S.sql_rows(40), lambda t: len(t))
        self.assertTrue(m["CSV"]["loss"]["type(int->text)"] > 0 and m["CSV"]["loss"]["null_to_empty"] > 0)
        self.assertNotIn("null_to_empty", m["TSV"]["loss"])
        self.assertIsNone(S.measure(S.mcp_nested(5), len)["CSV"])
        self.assertIn("absent_key_filled", S.measure(S.logs(40), len)["CSV"]["loss"])

    def test_break_even_counts_explanation(self):
        count = lambda t: -(-len(t.encode()) // 4)
        be = S.break_even(S.sql_rows, "TOON (subset)", count)
        self.assertIsInstance(be, int)
        self.assertGreater(be, 1)  # the explanation has a cost: one row is not enough
        d = S.sql_rows(be)
        self.assertLess(count(S.toon_enc(d)) + count(S.EXPLAIN["TOON (subset)"]), count(S.mini(d)))
        self.assertIsNone(S.break_even(S.mcp_nested, "TOON (subset)", count))
        self.assertEqual(S.break_even(S.mcp_nested, "CSV", count), "n/a")

    def test_run_prints_table_without_crash(self):
        b = io.StringIO()
        self.assertEqual(S.run(20, b), 0)
        out = b.getvalue()
        self.assertIn("| sql_rows | TOON (subset) |", out)
        self.assertRegex(out, r"\[(ESTIMATE bytes/4|MEASURED o200k proxy, not Claude tokenizer)\]")


if __name__ == "__main__":
    unittest.main()
