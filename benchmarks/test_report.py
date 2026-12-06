import json, os, tempfile, unittest, report, run

B = os.path.dirname(os.path.abspath(__file__))

R = lambda c, ok, cost, **k: {"config": c, "task": "t", "check_pass": ok, "total_cost_usd": cost, "duration_ms": 1000,
                              "usage": {"input_tokens": 10, "output_tokens": 5}, **k}
F = lambda rt, **k: {"fingerprint": {"runtime": rt, "model": "opus", "effort": "medium"}, **k}


class T(unittest.TestCase):
    def test_agg(self):
        a = {r["config"]: r for r in report.agg([R("A", True, 0.2), R("A", False, 0.4), R("B", False, 0.1)])}
        self.assertEqual(a["A"]["n"], 2)
        self.assertEqual(a["A"]["success_rate"], 0.5)
        self.assertAlmostEqual(a["A"]["cost_per_success"], 0.6)  # costo total / exitos
        self.assertIsNone(a["B"]["cost_per_success"])
        self.assertEqual(a["A"]["mean_tokens"], 15)

    def test_unknown_cost_never_zero(self):
        a = report.agg([R("A", True, 0.2), R("A", True, None)])[0]
        self.assertTrue(a["cost_unknown"])
        self.assertIsNone(a["cost_per_success"])

    def test_startup_handoff(self):
        a = report.agg([R("A", True, 1, startup_tokens=1000, handoff_tokens_est=10), R("A", True, 1, startup_tokens=2000)])[0]
        self.assertEqual((a["startup_tokens"], a["handoff_tokens_est"]), (1500, 10))

    def test_a0_contamination(self):
        a0 = lambda s, **k: R("A0", True, 1, startup_tokens=s, **F("original", **k))
        a1 = R("A1", True, 1, startup_tokens=30000, **F("off"))
        flags = lambda rows: [x for x in report.agg(rows) if x["config"] == "A0"][0]["flags"]
        self.assertEqual(flags([a0(20000), a1]), [])                                   # difiere: limpio
        self.assertTrue(flags([a0(30000), a1])[0].startswith("CONTAMINATED(startup"))  # igual que A1
        self.assertIn("unverified", flags([a0(20000)])[0])                             # sin A1: no verificable
        self.assertIn("observed", flags([a0(20000, contaminated=True), a1])[0])
        self.assertEqual([x["flags"] for x in report.agg([a1])], [[]])                 # solo A0 se audita

    def test_compare_and_recompute(self):
        raw = open(B + "/testdata/stream-sample.jsonl").read()
        d = tempfile.mkdtemp()
        os.makedirs(d + "/raw")
        rows = []
        for cfg in ("MD-direct", "MD-delegate"):  # misma muestra async para ambas; solo se verifica la mecanica
            open(d + "/raw/%s.jsonl" % cfg, "w").write(raw)
            rows.append({"config": cfg, "task": "t", "check_pass": True, "total_cost_usd": 0.01, "duration_ms": 10, "raw": "raw/%s.jsonl" % cfg,
                         "fingerprint": {"model": "haiku"}})
        open(d + "/r.jsonl", "w").write("\n".join(json.dumps(r) for r in rows))
        res = report.agg(report.recompute(d))  # los campos salen del raw, no del registro
        by = {r["config"]: r for r in res}
        self.assertEqual(by["MD-delegate"]["mean_tokens"], 16 + 3360 + 38644 + 145390)
        c = report.compare(res)[0]
        self.assertEqual(c["d_tokens"], (0, 0.0))
        self.assertEqual(c["overhead"], 9299 + by["MD-delegate"]["handoff_tokens_est"])
        self.assertEqual(report.delta(100, 150), (50, 50.0))
        self.assertEqual(report.delta(None, 1), (None, None))


unittest.main() if __name__ == "__main__" else None
