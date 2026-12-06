import json, os, sys, tempfile, unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "plugin", "runtime"))
import metrics as am


def asst(i, model, inp, out, cr, cw, cc=None):
    u = {"input_tokens": inp, "output_tokens": out, "cache_read_input_tokens": cr, "cache_creation_input_tokens": cw}
    if cc:
        u["cache_creation"] = cc
    return {"type": "assistant", "timestamp": "2026-01-01T00:00:00Z", "message": {"id": i, "model": model, "usage": u}}


def w(path, rows):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    open(path, "w").write("\n".join(json.dumps(r) for r in rows) + "\n")


PRICE_FLAT = {"in": 1, "out": 1, "cache_read": 1, "cache_write_5m": 1, "cache_write_1h": 1, "source": "test", "date": "2026-01-01"}


class T(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        os.environ["AAR_PROJECTS"] = self.d + "/p"; os.environ["AAR_HOME"] = self.d + "/rt"
        self.addCleanup(os.environ.pop, "AAR_PROJECTS", None); self.addCleanup(os.environ.pop, "AAR_HOME", None)
        s = self.d + "/p/proj/S1"
        w(s + ".jsonl", [asst("m1", "opus", 1, 5, 10, 20), asst("m1", "opus", 1, 9, 10, 20),  # dup: gana la ultima
                         asst("m2", "opus", 2, 3, 100, 0),
                         {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "tu1", "content": "x" * 400}]}}])
        w(s + "/subagents/agent-a1.jsonl", [asst("s1", "sonnet", 4, 6, 0, 8)])
        json.dump({"agentType": "scout", "toolUseId": "tu1", "spawnDepth": 2}, open(s + "/subagents/agent-a1.meta.json", "w"))
        os.makedirs(self.d + "/rt")
        json.dump({"prices_usd_per_mtok": {"opus": PRICE_FLAT}}, open(self.d + "/rt/config.json", "w"))

    def run_(self):
        return am.aggregate([am.analyze(am.select(type("A", (), {"session": "S1", "all": 0, "today": 0, "week": 0})())[0])])

    def test_all(self):
        r = self.run_()
        self.assertEqual(r["models"]["opus"]["out"], 12)       # dedupe: 9+3
        self.assertEqual(r["models"]["opus"]["in"], 3)
        self.assertEqual(r["models"]["sonnet"]["in"], 4)        # atribucion subagente
        self.assertEqual(r["agents"]["scout"]["models"], ["sonnet"])
        self.assertEqual(r["max_spawn_depth"], 2)
        self.assertEqual(r["handoff"][0]["tokens_est"], 100)    # 400 chars / 4
        self.assertEqual(r["main_peak_context_tokens"], 102)
        self.assertIsNone(r["models"]["sonnet"]["cost_usd"])    # precio faltante
        self.assertIsNone(r["total_cost_usd"])
        self.assertAlmostEqual(r["models"]["opus"]["cost_usd"], (3 + 12 + 110 + 20) / 1e6)
        self.assertEqual(r["models"]["opus"]["price"], {"source": "test", "date": "2026-01-01"})
        # interno vs handoff, separados por agentType
        self.assertEqual((r["agents"]["scout"]["tokens"]["out"], r["agents"]["scout"]["handoff_tokens_est"]), (6, 100))
        self.assertEqual(r["main"]["out"], 12)
        self.assertIn("ESTIMATE", am.fmt(r, "summary"))

    def hb(self, i, n):
        return {"type": "assistant", "message": {"id": i, "model": "sonnet", "usage": {"input_tokens": 1}, "content": [
            {"type": "tool_use", "name": "SubagentHandback", "input": {"message": "m" * n}}]}}

    def test_resumed_agent_counts_every_handback(self):
        s = self.d + "/p/proj/S1"
        w(s + "/subagents/agent-a1.jsonl", [self.hb("h1", 10), asst("x", "sonnet", 1, 1, 0, 0), self.hb("h2", 20), self.hb("h3", 30)])
        rows = [asst("m1", "opus", 1, 1, 0, 0)] + [{"type": "attachment", "attachment": {"type": "queued_command", "prompt": "<task-notification><task-id>a1</task-id><status>completed</status></task-notification>"}}] * 2
        w(s + ".jsonl", rows)
        r = self.run_()
        self.assertEqual((r["handbacks"], r["completion_notices"], r["agents"]["scout"]["handbacks"]), (3, 2, 3))
        self.assertIn("hand-backs (SubagentHandback calls, one per run incl. resumed agents): 3", am.fmt(r, "agents"))

    def test_missing_fields_are_na_not_crash(self):
        s = self.d + "/p/proj/S1"
        bare = {"type": "assistant", "message": {"id": "b", "model": "opus"}}      # no usage at all
        nousage = {"type": "assistant", "message": {"id": "c", "model": "opus", "usage": {"output_tokens": 2}}}
        w(s + ".jsonl", [bare, nousage, {"type": "assistant", "message": None}, {"type": "attachment", "attachment": {"type": "queued_command", "prompt": None}}])
        w(s + "/subagents/agent-a1.jsonl", [{"type": "assistant", "message": {"id": "z", "usage": {"output_tokens_details": None, "cache_creation": None}}}])
        r = self.run_()
        out = am.fmt(r, "summary")
        self.assertIn("thinking_tokens=N/A", out)
        self.assertIn("5m=N/A 1h=N/A", out)
        self.assertEqual(r["handbacks"], 0)

    def test_present_fields_not_na(self):
        s = self.d + "/p/proj/S1"
        u = {"input_tokens": 1, "output_tokens_details": {"thinking_tokens": 0}, "cache_creation": {"ephemeral_5m_input_tokens": 0, "ephemeral_1h_input_tokens": 0}}
        w(s + ".jsonl", [{"type": "assistant", "message": {"id": "q", "model": "opus", "usage": u}}])
        out = am.fmt(self.run_(), "summary")
        self.assertIn("thinking_tokens=0", out)
        self.assertIn("5m=0 1h=0", out)

    def test_price_not_dict(self):
        self.assertIsNone(am.price_for("N/A", {"opus": "N/A", "N/A": "N/A"}))
        self.assertIsNone(am.price_for("claude-opus-4", {"opus": "N/A"}))
        P = {"opus": "N/A"}
        self.assertIsNone(am.msg_cost("opus", {"input_tokens": 1}, P))

    def test_async_handoff(self):
        s = self.d + "/p/proj/S1"
        rows = [asst("m1", "opus", 1, 1, 0, 0),
                {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "tu2", "content": [{"type": "text", "text": "a" * 349}]}]}},
                {"type": "attachment", "attachment": {"type": "queued_command", "prompt": '<agent-message from="a2">' + "r" * 975 + "</agent-message>"}}]
        w(s + ".jsonl", rows)
        w(s + "/subagents/agent-a2.jsonl", [asst("s2", "sonnet", 1, 1, 0, 0)])
        json.dump({"agentType": "worker", "toolUseId": "tu2"}, open(s + "/subagents/agent-a2.meta.json", "w"))
        os.remove(s + "/subagents/agent-a1.jsonl")
        r = self.run_()
        h = r["handoff"][0]
        self.assertEqual((h["mode"], h["chars"]), ("async", 349 + len('<agent-message from="a2">') + 975 + len("</agent-message>")))
        self.assertIn("async=1", am.fmt(r, "agents"))

    def test_sync_mode_label(self):
        self.assertEqual(self.run_()["handoff"][0]["mode"], "sync")

    def test_cost_tiers_and_cache_split(self):
        P = {"opus": dict(PRICE_FLAT, cache_write_5m=2, cache_write_1h=4),
             "haiku": {"in": 1, "out": 5, "cache_read": 0.1, "cache_write_5m": 1.25, "cache_write_1h": 2,
                       "tier_over_100k": {"in": 2, "out": 10, "cache_read": 0.2, "cache_write_5m": 2.5, "cache_write_1h": 4}}}
        # 1h/5m del usage: 10*2 + 20*4
        u = asst("x", "opus", 0, 0, 0, 30, {"ephemeral_5m_input_tokens": 10, "ephemeral_1h_input_tokens": 20})["message"]["usage"]
        self.assertAlmostEqual(am.msg_cost("opus", u, P) * 1e6, 100)
        # sin desglose: todo a tarifa 5m
        u = asst("x", "opus", 0, 0, 0, 30)["message"]["usage"]
        self.assertAlmostEqual(am.msg_cost("opus", u, P) * 1e6, 60)
        # haiku por substring de modelo; debajo y encima de 100k (input+cache_read+cache_write)
        lo = asst("x", "claude-haiku-4-5", 1000, 1000, 50000, 0)["message"]["usage"]
        hi = asst("x", "claude-haiku-4-5", 1000, 1000, 99000, 1)["message"]["usage"]  # suma 100001
        self.assertAlmostEqual(am.msg_cost("claude-haiku-4-5", lo, P) * 1e6, 1000 + 5000 + 5000)
        self.assertAlmostEqual(am.msg_cost("claude-haiku-4-5", hi, P) * 1e6, 2000 + 10000 + 19800 + 2.5)
        # tarifa incompleta o modelo sin precio -> None, nunca 0
        self.assertIsNone(am.msg_cost("opus", lo, {"opus": {"in": 1}}))
        self.assertIsNone(am.msg_cost("sonnet", lo, P))


def use(tid, name, inp, ts, ctx=0):
    return {"type": "assistant", "timestamp": ts, "cwd": "/w/proj", "message": {"id": "m" + tid, "model": "opus", "usage": {"input_tokens": ctx},
            "content": [{"type": "tool_use", "id": tid, "name": name, "input": inp}]}}


def res(tid, text):
    return {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": tid, "content": text}]}}


class Routing(unittest.TestCase):
    """Patron real: lectura previa + delegacion + bloqueo de edit + retoque + reanudacion."""
    def setUp(self):
        self.d = tempfile.mkdtemp()
        os.environ["AAR_PROJECTS"] = self.d + "/p"; os.environ["AAR_HOME"] = self.d + "/rt"
        self.addCleanup(os.environ.pop, "AAR_PROJECTS", None); self.addCleanup(os.environ.pop, "AAR_HOME", None)
        self.s = self.d + "/p/proj/S9"
        T = lambda n: "2026-01-01T00:00:%02dZ" % n
        w(self.s + ".jsonl", [
            {"type": "user", "timestamp": T(0), "cwd": "/w/proj", "message": {"content": "SECRET PROMPT"}},
            use("t1", "Read", {"file_path": "/w/proj/src/a.py"}, T(2), 100),
            use("t2", "Bash", {"command": "cat src/b.py | head -5 && sed -n '1,5p' src/c.py"}, T(4), 200),
            use("t3", "Agent", {"subagent_type": "aar:implementer", "run_in_background": True, "prompt": "SECRET"}, T(10), 300),
            res("t3", "a" * 50),
            use("t4", "Edit", {"file_path": "/w/proj/src/a.py"}, T(12), 400),
            res("t4", "PreToolUse:Edit hook error: Runtime: el orquestador no edita"),
            {"type": "attachment", "attachment": {"type": "queued_command", "prompt": '<agent-message from="a1">' + "r" * 400 + "</agent-message>"}},
            use("t5", "Bash", {"command": "python3 - <<EOF\nopen(p).write(1)\nEOF"}, T(20), 250),
            use("t6", "SendMessage", {"to": "a1", "message": "SECRET"}, T(22), 260),
            res("t6", json.dumps({"success": True, "message": "Resuming agent a1", "resumedAgentId": "a1"})),
            use("t7", "Agent", {"subagent_type": "aar:implementer", "prompt": "SECRET"}, T(24), 270),
            use("t7", "Agent", {"subagent_type": "aar:implementer", "prompt": "SECRET"}, T(24), 270),  # dup line: una sola
            use("t8", "SendMessage", {"to": "main", "message": "x"}, T(26), 280),
            res("t8", json.dumps({"success": False, "error": "agent not found"}))])
        w(self.s + "/subagents/agent-a1.jsonl", [
            {"type": "user", "cwd": "/w/proj"},
            use("s1", "Read", {"file_path": "/w/proj/src/a.py"}, "", 1), use("s2", "Edit", {"file_path": "/w/proj/src/a.py"}, "", 1),
            use("s3", "Read", {"file_path": "/w/proj/src/b.py"}, "", 1), use("s4", "Read", {"file_path": "/w/proj/src/z.py"}, "", 1),
            use("s5", "Bash", {"command": "cat src/c.py"}, "", 1), use("s6", "Edit", {"file_path": "/w/proj/src/c.py"}, "", 1),
            use("s7", "Read", {"file_path": "/w/proj/src/c.py"}, "", 1)])  
        json.dump({"agentType": "aar:implementer", "toolUseId": "t3"}, open(self.s + "/subagents/agent-a1.meta.json", "w"))

    def test_routing(self):
        r = am.routing(self.s + ".jsonl")
        self.assertEqual((r["delegation_count"], r["new_worker_inits"], r["worker_reuse"]), (2, 1, 1))
        self.assertEqual((r["continuations"], r["sendmessage_failed"], r["handoffs"][0]["continuations"]), ({"a1": 1}, 1, 1))
        self.assertEqual((r["ops_before_first_delegation"], r["time_to_first_delegation_s"]), (2, 10.0))
        self.assertEqual(r["blocked_edit_attempts"], 1)
        self.assertEqual(r["post_handoff_corrections"], 2)  # SendMessage a1 + Agent del mismo tipo
        # a.py: releido pero editado despues (necesario); b.py: duplicado; c.py (cat previo): editado por el subagente = necesario; z.py: no previo
        self.assertEqual(r["duplicate_discovery_indicator"], {"files": 1, "paths": ["src/b.py"]})
        self.assertEqual(r["main_context"], {"initial": 100, "max": 400, "final": 280})
        h = r["handoffs"][0]
        self.assertEqual((h["mode"], h["ack_chars"], h["report_chars"]), ("async", 50, len('<agent-message from="a1">') + 400 + len("</agent-message>")))
        self.assertNotIn("SECRET", json.dumps(r))
        self.assertNotIn("SECRET", am.fmt_routing([r]))
        self.assertIn("heuristic", am.fmt_routing([r]))

    def test_mark_and_outcome(self):
        am.main(["--mark", "S9", "partial", "--note", "n" * 300])
        o = json.load(open(self.d + "/rt/state/S9/outcome.json"))
        self.assertEqual((o["outcome"], len(o["note"])), ("partial", 200))
        self.assertFalse([f for f in os.listdir(self.d + "/rt/state/S9") if f.endswith(".tmp")])
        with self.assertRaises(SystemExit):
            am.main(["--mark", "../x", "fail"])
        with self.assertRaises(SystemExit):
            am.main(["--mark", "S9", "meh"])
        r = am.routing(self.s + ".jsonl")
        self.assertEqual(r["outcome"]["outcome"], "partial")
        agg = am.aggregate([am.analyze(self.s + ".jsonl")])
        self.assertEqual(agg["by_outcome"]["partial"]["sessions"], 1)
        self.assertIn("observational, no control group", am.fmt(agg, "summary_outcome"))
        self.assertIn("outcome=partial", am.fmt(agg, "summary"))

    def test_cli(self):
        import contextlib, io
        for argv, want in ((["--routing", "--session", "S9"], "delegations=2"), (["--json", "--session", "S9"], '"routing"'),
                           (["--summary", "--week"], "per manual outcome")):
            b = io.StringIO()
            with contextlib.redirect_stdout(b):
                self.assertEqual(am.main(argv), 0)
            self.assertIn(want, b.getvalue())


unittest.main() if __name__ == "__main__" else None
