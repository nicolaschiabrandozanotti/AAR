"""Telemetry regressions (run.py / run_mt.py / impl_metrics.py): cumulative --resume accounting, dedupe by message.id, handoff modes, UNKNOWN cost."""
import copy, json, os, sys, unittest

B = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, B)
sys.path.insert(0, os.path.join(B, "fixtures"))
import impl_metrics, run, run_mt

SAMPLE = [json.loads(l) for l in open(os.path.join(B, "testdata", "stream-sample.jsonl")) if l.strip()]


def res(cost, mu):
    return {"type": "result", "total_cost_usd": cost, "modelUsage": mu}


def mu(i, o, cr, cc, cost=0.0, win=200000):
    return {"inputTokens": i, "outputTokens": o, "cacheReadInputTokens": cr, "cacheCreationInputTokens": cc, "costUSD": cost, "contextWindow": win}


def asst(mid, usage, tools=(), parent=None):
    return {"type": "assistant", "parent_tool_use_id": parent,
            "message": {"id": mid, "usage": usage, "content": [{"type": "tool_use", "id": t[0], "name": t[1], "input": t[2] if len(t) > 2 else {}} for t in tools]}}


U = lambda i, o, cr, cc: {"input_tokens": i, "output_tokens": o, "cache_read_input_tokens": cr, "cache_creation_input_tokens": cc}


class Resume(unittest.TestCase):
    def test_cost_is_cumulative_so_turn_cost_is_a_delta(self):
        c0, c1 = run_mt.cum_usage(res(0.4072, {"m": mu(5, 100, 40000, 2000)})), run_mt.cum_usage(res(0.5865, {"m": mu(10, 230, 83000, 4000)}))
        d, err = run_mt.delta_usage(c1, c0)
        self.assertEqual(err, [])
        self.assertAlmostEqual(d["cost"], 0.1793, places=4)
        d0, _ = run_mt.delta_usage(c0, None)
        self.assertEqual(d0["cost"], 0.4072)  # T0 is its own value
        self.assertAlmostEqual(d["cost"] + d0["cost"], 0.5865)  # never sum the cumulative values

    def test_modelusage_cumulative_per_model_and_static_fields_not_subtracted(self):
        c0 = run_mt.cum_usage(res(0.3, {"opus": mu(5, 100, 40000, 2000, win=1000000)}))
        c1 = run_mt.cum_usage(res(0.5, {"opus": mu(9, 160, 80000, 2000, win=1000000), "haiku": mu(3, 40, 0, 900)}))
        d, err = run_mt.delta_usage(c1, c0)
        self.assertEqual(err, [])
        self.assertEqual(d["mu"]["opus"]["inputTokens"], 4)
        self.assertEqual(d["mu"]["haiku"]["outputTokens"], 40)  # new model: its whole value is the delta
        self.assertNotIn("contextWindow", d["mu"]["opus"])

    def test_cache_reads_and_writes_per_turn(self):
        cum = [run_mt.cum_usage(res(0.1 * (k + 1), {"m": mu(5 * (k + 1), 50 * (k + 1), 40000 * (k + 1) + 3000 * k * (k + 1) // 2, 2000 + 500 * k)})) for k in range(3)]
        reads, writes, prev = [], [], None
        for c in cum:
            d, err = run_mt.delta_usage(c, prev)
            self.assertEqual(err, [])
            reads.append(d["mu"]["m"]["cacheReadInputTokens"]); writes.append(d["mu"]["m"]["cacheCreationInputTokens"])
            prev = c
        self.assertEqual(reads, [40000, 43000, 46000])
        self.assertEqual(writes, [2000, 500, 500])  # cumulative 2000, 2500, 3000

    def test_non_monotonic_cumulative_is_invalid(self):
        c0 = run_mt.cum_usage(res(0.5, {"m": mu(5, 100, 40000, 2000)}))
        for cur in (res(0.5, {"m": mu(5, 99, 40000, 2000)}),  # a field decreases
                    res(0.4, {"m": mu(5, 100, 40000, 2000)}),  # cost decreases
                    res(0.6, {"other": mu(5, 100, 40000, 2000)})):  # model disappears
            _, err = run_mt.delta_usage(run_mt.cum_usage(cur), c0)
            self.assertEqual(err, ["cumulative_not_monotonic"], cur)


class Dedupe(unittest.TestCase):
    def stream(self, dup):
        ev = [{"type": "system", "subtype": "init", "model": "opus"}]
        for blk in range(dup):  # one event per content block, same message.id, output grows
            ev.append(asst("m1", U(5, 10 * (blk + 1), 30000, 100), [("t%d" % blk, "Read")]))
        ev.append(asst("m2", U(5, 7, 30500, 0)))
        ev.append(res(0.1, {"opus": mu(10, 37, 60500, 100)}))
        return ev

    def test_observe_counts_message_once_and_last_usage_wins(self):
        o1, o3 = run.observe(self.stream(1)), run.observe(self.stream(3))
        self.assertEqual(o1["startup_tokens"], o3["startup_tokens"])
        self.assertEqual(o3["tool_calls"], {"Read": 3})  # tool_use blocks are distinct ids

    def test_impl_metrics_dedupes_by_message_id(self):
        msgs = impl_metrics.actor_msgs(self.stream(3))
        self.assertEqual([m["id"] for m in msgs], ["m1", "m2"])
        self.assertEqual(impl_metrics.utokens(msgs[0]["usage"])["output"], 30)  # last event of the id
        self.assertEqual(len(msgs[0]["tools"]), 3)

    def test_duplicated_identical_event_does_not_double_tools(self):
        ev = self.stream(1) + [self.stream(1)[1]]
        self.assertEqual(len(impl_metrics.actor_msgs(ev)[0]["tools"]), 1)
        self.assertEqual(impl_metrics.analyze(ev)["tool_calls"]["total"], {"Read": 1})


class Handoff(unittest.TestCase):
    def test_async_uses_handback_report(self):
        o = run.observe(SAMPLE)
        self.assertEqual(o["handoff_mode"], "async")
        self.assertGreater(o["handoff_chars"], o["ack_chars"] * 0.5)
        self.assertEqual(impl_metrics.analyze(SAMPLE)["handoffs"][0]["mode"], "async")

    def test_ack_without_notification_is_missing(self):
        ev = [e for e in SAMPLE if e.get("subtype") != "task_notification"]
        self.assertEqual(run.observe(ev)["handoff_mode"], "missing")
        self.assertEqual(impl_metrics.analyze(ev)["handoffs"][0]["mode"], "missing")
        r, _, _ = run.fields(ev, "opus")
        self.assertIn("handoff_missing", r["telemetry_errors"])
        self.assertFalse(r["telemetry_valid"])

    def test_sync_result_is_a_report_not_an_ack(self):
        ev = [asst("m1", U(1, 1, 1, 1), [("tu", "Agent", {"subagent_type": "aar:scout"})]),
              {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "tu", "content": "status: PASS\nfound x"}]}},
              res(0.1, {"opus": mu(1, 1, 1, 1)})]
        self.assertEqual(run.observe(ev)["handoff_mode"], "sync")
        self.assertEqual(impl_metrics.analyze(ev)["handoffs"][0]["mode"], "sync")


class Unknown(unittest.TestCase):
    def test_missing_or_non_numeric_cost_is_unknown_not_zero(self):
        for cost in (None, "0.1", True):
            ev = [asst("m1", U(1, 1, 1, 1)), {"type": "result", "total_cost_usd": cost, "modelUsage": {"opus": mu(1, 1, 1, 1)}}]
            r, _, _ = run.fields(ev, "opus")
            self.assertIn("no_cost", r["telemetry_errors"], cost)
            self.assertFalse(r["telemetry_valid"])

    def test_no_modelusage_is_invalid(self):
        r, _, _ = run.fields([asst("m1", U(1, 1, 1, 1)), {"type": "result", "total_cost_usd": 0.1}], "opus")
        self.assertIn("no_modelUsage", r["telemetry_errors"])

    def test_single_turn_tokens_come_from_last_result_unaccumulated(self):
        ev = [asst("m1", U(1, 1, 1, 1)), res(9.9, {"opus": mu(1, 1, 1, 1)}), res(0.2, {"opus": mu(7, 11, 13, 17), "haiku": mu(2, 3, 5, 7)})]
        a = impl_metrics.analyze(ev)
        self.assertEqual(a["tokens_by_model"]["opus"]["output"], 11)
        self.assertEqual(a["total_cost_usd"], 0.2)
        self.assertEqual(a["total_processed"], 7 + 11 + 13 + 17 + 2 + 3 + 5 + 7)


if __name__ == "__main__":
    unittest.main()
