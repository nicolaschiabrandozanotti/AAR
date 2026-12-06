import os, sys, unittest

B = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, B)
import impl_metrics as M

U = lambda o: {"input_tokens": 1, "output_tokens": o, "cache_read_input_tokens": 10, "cache_creation_input_tokens": 0}


def a(mid, o, *tools):
    return {"type": "assistant", "message": {"id": mid, "usage": U(o), "content": [{"type": "tool_use", "id": t[0], "name": t[1], "input": t[2] if len(t) > 2 else {}} for t in tools]}}


def r(tid, err=False):
    return {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": tid, "content": "x", "is_error": err}]}}


class T(unittest.TestCase):
    def test_phases(self):
        ev = [a("1", 1), a("2", 2, ("a", "Read")), a("3", 3, ("b", "Grep")), a("4", 4, ("c", "Bash", {"command": "ls src"})),
              a("5", 5, ("d", "Edit")), a("6", 6, ("e", "Bash", {"command": "python3 -m unittest discover 2>&1"})),
              a("7", 7, ("f", "Read")), a("8", 8, ("g", "Bash", {"command": "sed -i s/a/b/ x.py"})), a("9", 9),
              a("10", 10, ("h", "Agent", {"subagent_type": "aar:reviewer"}))]
        p = M.analyze(ev)["phases"]
        by = {k: v["messages"] for k, v in p["by_phase"].items()}
        self.assertEqual(by, {"planning": 1, "discovery": 3, "implementation": 2, "validation": 2, "unattributed": 1, "review": 1})
        self.assertTrue(p["approximate"])

    def test_retries_errors_and_escalations(self):
        ev = [a("1", 1, ("a", "Bash", {"command": "ls"})), r("a", True), a("2", 1, ("b", "Bash", {"command": "ls"})), r("b"),
              a("3", 1, ("c", "Agent", {"subagent_type": "aar:worker", "model": "haiku", "effort": "low"})),
              a("4", 1, ("d", "Agent", {"subagent_type": "aar:worker", "model": "sonnet", "effort": "low"})),
              a("5", 1, ("e", "Agent", {"subagent_type": "aar:scout", "model": "haiku"})), a("6", 1, ("f", "Agent", {"subagent_type": "aar:scout", "model": "haiku"}))]
        m = M.analyze(ev)
        self.assertEqual((m["tool_errors"], m["retries"], m["escalations"]), (1, 1, 1))

    def test_router_direct_discovery_flag_and_effort_join(self):
        ev = [a("1", 1, ("a", "Agent", {"subagent_type": "aar:scout", "description": "d" * 200})), a("2", 1, ("b", "Read")),
              a("3", 1, ("c", "Agent", {"subagent_type": "aar:impl"})),
              {"type": "system", "subtype": "task_started", "task_id": "x1", "tool_use_id": "a", "subagent_type": "aar:scout", "spawn_depth": 1}]
        m = M.analyze(ev, state={"present": True, "agents": [{"agent_id": "x1", "effort": "low"}]})
        c = m["router"]["agent_calls"]
        self.assertEqual([x["direct_discovery_before"] for x in c], [False, True])
        self.assertEqual(c[0]["effort_observed"], "low")
        self.assertEqual(len(c[0]["description"]), 80)
        self.assertEqual(m["max_depth"], 1)

    def test_subagent_tokens_depth_and_unattributed(self):
        sub = {"agent_id": "x1", "meta": {"agentType": "aar:scout", "model": "haiku", "spawnDepth": 2}, "entries": [
            {"type": "assistant", "message": {"id": "s1", "model": "claude-haiku-x", "usage": U(5), "content": []}}]}
        ev = [a("1", 1), {"type": "result", "total_cost_usd": 0.1, "modelUsage": {"o": {"inputTokens": 100, "outputTokens": 0}}}]
        m = M.analyze(ev, [sub])
        self.assertEqual((m["max_depth"], m["agents"][0]["tokens"]["output"], m["agents"][0]["model"]), (2, 5, "claude-haiku-x"))
        self.assertEqual(m["phases"]["unattributed_tokens"], 100 - (12 + 16))

    def test_bash_write_detection(self):
        for c, w in (("cat x > y.py", True), ("python3 -m unittest 2>&1 | tail", False), ("git diff > /dev/null", False), ("echo a >> f", True),
                     ("mv a b", True), ("ls -la", False), ("python3 - <<'EOF'\nprint(1)\nEOF", True)):
            self.assertEqual(M.bash_writes(c), w, c)


if __name__ == "__main__":
    unittest.main()
