import json, os, random, sys, tempfile, unittest

B = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [B, os.path.join(B, "fixtures")]
import report_mt, run, run_mt, gen_mt


def rows(size, arm, costs, toks, rep=1, err=None, ctx0=40000):
    return [{"type": "turn", "run_id": "mt-x-%s-%s-r%d" % (size, arm, rep), "size": size, "arm": arm, "rep": rep, "turn": t, "cost_turn": c, "total_cost_usd": c, "total_processed": k,
             "orchestrator_context": ctx0 + 1000 * t, "semantic": True, "strict": t == 0, **({"error": err} if err and t == 3 else {})} for t, (c, k) in enumerate(zip(costs, toks))]


class T(unittest.TestCase):
    def test_crossover_cost_and_tokens_separately(self):
        rs = rows("s", "MD-direct", [1, 1, 1, 1], [10, 10, 10, 10]) + rows("s", "MD-delegate", [3, .2, .2, .2], [5, 30, 30, 30])
        c = report_mt.compare(report_mt.agg(rs))[0]
        self.assertEqual((c["crossover_cost"], c["crossover_tokens"]), (3, 0))  # costo: 3.6<=4 en T3; tokens: 5<=10 ya en T0
        self.assertEqual([round(x, 2) for x in c["d_cost_cum"]], [2, 1.2, 0.4, -0.4])

    def test_no_crossover_and_unknown(self):
        rs = rows("m", "MD-direct", [1, 1, 1, 1], [1, 1, 1, 1]) + rows("m", "MD-delegate", [2, 2, 2, 2], [2, 2, 2, 2])
        c = report_mt.compare(report_mt.agg(rs))[0]
        self.assertEqual((c["crossover_cost"], c["crossover_tokens"]), (None, None))
        rs = rows("m", "MD-direct", [1, 1, 1, 1], [1] * 4) + rows("m", "MD-delegate", [2, None, 2, 2], [2] * 4)
        c = report_mt.compare(report_mt.agg(rs))[0]
        self.assertEqual(c["crossover_cost"], "UNKNOWN")  # costo desconocido contagia, nunca 0
        self.assertIsNone(c["d_cost_cum"][1])

    def test_incomplete_or_failed_runs_excluded_and_reps_averaged(self):
        rs = (rows("l", "MD-direct", [1, 1, 1, 1], [1] * 4) + rows("l", "MD-direct", [3, 3, 3, 3], [3] * 4, rep=2) + rows("l", "MD-delegate", [2, 0, 0, 0], [2] * 4)
              + rows("l", "MD-delegate", [9, 9, 9, 9], [9] * 4, rep=2, err="timeout") + rows("l", "MD-delegate", [9, 9], [9, 9], rep=3))
        ag = report_mt.agg(rs)
        self.assertEqual(ag[("l", "MD-direct", 3)]["n"], 2)
        self.assertEqual(ag[("l", "MD-direct", 3)]["cost_cum"], 8)  # media de 4 y 12
        self.assertEqual(ag[("l", "MD-delegate", 3)]["n"], 1)

    def test_deterministic_regardless_of_row_order(self):
        rs = rows("s", "MD-direct", [1, 2, 3, 4], [1, 2, 3, 4]) + rows("s", "MD-delegate", [4, 3, 2, 1], [4, 3, 2, 1]) + rows("m", "MD-direct", [1, 1, 1, 1], [1] * 4) + rows("m", "MD-delegate", [1, 1, 1, 1], [1] * 4)
        a = report_mt.render([dict(r) for r in rs])
        sh = [dict(r) for r in rs]
        random.Random(3).shuffle(sh)
        self.assertEqual(a, report_mt.render(sh))
        self.assertIn("crossover costo=T", a)
        self.assertIn("== corridas x turnos ==", a)
        self.assertEqual(a.count("\nmt-"), 2)

    def test_recompute_from_fake_streams(self):
        t = json.load(open(B + "/fixtures/mt-s/turns.json"))["turns"]
        ans = "\n".join("%s | %s:%d | %s" % (e["name"], e["file"], e["line"], ", ".join(e["flags"])) for e in t[0]["truth"]["entrypoints"])
        ev = [{"type": "system", "subtype": "init", "session_id": "S", "model": "claude-opus-x", "agents": ["aar:scout"]},
              {"type": "assistant", "parent_tool_use_id": None, "message": {"id": "a", "usage": {"input_tokens": 1, "cache_read_input_tokens": 900, "cache_creation_input_tokens": 100}, "content": [{"type": "tool_use", "id": "g", "name": "Grep", "input": {}}]}},
              {"type": "user", "parent_tool_use_id": None, "message": {"content": [{"type": "tool_result", "tool_use_id": "g", "content": "é" * 10}]}},
              {"type": "result", "session_id": "S", "result": ans, "total_cost_usd": 0.5, "duration_ms": 9, "num_turns": 2, "is_error": False,
               "modelUsage": {"claude-opus-x": {"inputTokens": 1, "outputTokens": 10, "cacheReadInputTokens": 900, "cacheCreationInputTokens": 100, "costUSD": 0.5}}}]
        d = tempfile.mkdtemp()
        os.makedirs(d + "/raw")
        open(d + "/raw/x.jsonl", "w").write("\n".join(json.dumps(e) for e in ev))
        row = {"type": "turn", "run_id": "r", "size": "s", "arm": "MD-direct", "rep": 1, "turn": 0, "raw": "raw/x.jsonl", "fingerprint": {"model": "opus"}, "cost_cum": 0.5, "tokens_cum": 1011}
        out = report_mt.recompute([row], d)[0]
        self.assertEqual((out["semantic"], out["strict"], out["total_processed"], out["tool_result_bytes"], out["additional_discovery"], out["treatment_ok"]), (True, True, 1011, 20, {"Grep": 1}, True))
        self.assertEqual(out["orchestrator_context"], 1001)
        m = run_mt.turn_metrics(ev, "opus", t[0], 0, "Delegá el discovery a aar:scout.", None)[0]
        self.assertFalse(m["treatment_ok"])  # MB sin Agent aar:scout

    def test_recompute_deltas_and_sem_v1_v2(self):
        t = json.load(open(B + "/fixtures/mt-s/turns.json"))["turns"]
        ans = ["\n".join("%s | %s:%d | %s" % (e["name"], e["file"], e["line"], ", ".join(e["flags"])) for e in t[0]["truth"]["entrypoints"]),
               "prod.yaml fija %d%%, precedencia sobre base.yaml. staging.yaml no aplica." % t[1]["truth"]["value"]]
        mk = lambda a, c, out: [{"type": "system", "subtype": "init", "session_id": "S", "model": "claude-opus-x", "agents": []},
                                {"type": "result", "session_id": "S", "result": a, "total_cost_usd": c, "duration_ms": 9, "num_turns": 1, "is_error": False,
                                 "modelUsage": {"claude-opus-x": {"inputTokens": 1, "outputTokens": out, "cacheReadInputTokens": 0, "cacheCreationInputTokens": 0, "costUSD": c}}}]
        d = tempfile.mkdtemp()
        os.makedirs(d + "/raw")
        rs = []
        for i, (c, out) in enumerate([(0.4, 100), (0.5, 160)]):  # acumulados de sesion
            open(d + "/raw/x%d.jsonl" % i, "w").write("\n".join(json.dumps(e) for e in mk(ans[i], c, out)))
            rs.append({"type": "turn", "run_id": "r", "size": "s", "arm": "MD-direct", "rep": 1, "turn": i, "raw": "raw/x%d.jsonl" % i, "fingerprint": {"model": "opus"}, "cost_turn": c, "total_cost_usd": c,
                       "semantic": i == 1, "strict": True, "cost_cum": 99, "tokens_cum": 99})
        out = report_mt.recompute(rs[::-1], d)  # el orden de entrada no importa
        o = {r["turn"]: r for r in out}
        self.assertEqual([round(o[0]["cost_turn"], 4), round(o[1]["cost_turn"], 4)], [0.4, 0.1])
        self.assertEqual((o[1]["total_processed"], o[1]["tokens_by_model"]["claude-opus-x"]["output"]), (60, 60))
        self.assertEqual((o[0]["sem_v1"], o[0]["semantic"], o[1]["sem_v1"], o[1]["semantic"], o[0]["cost_turn_v1"]), (False, True, True, True, 0.4))
        self.assertEqual(round(report_mt.runs(out)["r"][1]["_cum"], 4), 0.5)
        self.assertIn("n>Y", report_mt.render(out))


if __name__ == "__main__":
    unittest.main()
