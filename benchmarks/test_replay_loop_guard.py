import io, json, os, sys, tempfile, unittest, contextlib, shutil

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import replay_loop_guard as R


def tu(i, name, inp):
    return {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": i, "name": name, "input": inp}]}}


def tr(i, res, err=False):
    return {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": i, "content": json.dumps(res), "is_error": err}]}, "toolUseResult": res}


class T(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.f = self.d + "/proj/S1.jsonl"
        os.makedirs(self.d + "/proj")

    def write(self, rows, name=None):
        with open(name or self.f, "w") as f:
            f.write("\n".join(json.dumps(r) for r in rows) + "\nBROKEN{\n")

    def test_loop_advisory_and_outcome(self):
        rows = []
        for i in range(3):
            rows += [tu("a%d" % i, "Bash", {"command": "pytest -x"}), tr("a%d" % i, {"stdout": "FAILED", "stderr": "", "durationMs": i})]
        rows += [tu("e", "Edit", {"file_path": "/x/f.py"}), tr("e", {"ok": 1})]
        self.write(rows)
        S, ps = R.replay(self.d)
        self.assertEqual((S["sessions"], S["tool_calls"], S["loop_repeat"], S["loop_advisory"]), (1, 4, 1, 1))
        self.assertEqual(S["advisory:Bash:edit_followed"], 1)

    def test_dup_read_unchanged_until_edit_and_policy_detail(self):
        fp = self.d + "/policy-detail.md"
        rows = []
        for i in range(3):
            rows += [tu("r%d" % i, "Read", {"file_path": fp}), tr("r%d" % i, {"file": {"content": "x"}})]
        rows += [tu("w", "Write", {"file_path": fp}), tr("w", {"ok": 1}), tu("r9", "Read", {"file_path": fp}), tr("r9", {"file": {"content": "y"}})]
        self.write(rows)
        S, _ = R.replay(self.d)
        self.assertEqual((S["dup_read"], S["dup_read_advisory"], S["policy_detail_reads"], S["read_calls"]), (2, 1, 4, 4))

    def test_coach_per_pattern_and_subagent_thread(self):
        rows = [tu("g1", "Bash", {"command": "grep -r foo ."}), tr("g1", {"stdout": ""}), tu("g2", "Bash", {"command": "grep -rn bar src"}), tr("g2", {"stdout": ""})]
        self.write(rows)
        sub = self.d + "/proj/S1/subagents/agent-a1.jsonl"
        os.makedirs(os.path.dirname(sub))
        self.write([tu("s1", "Bash", {"command": "grep -R baz ."}), tr("s1", {"stdout": ""})], sub)
        S, ps = R.replay(self.d)
        self.assertEqual((S["coach_grep_r"], ps["grep_r"], S["threads"]), (3, 1, 1))

    def test_output_is_sanitized(self):
        self.write([tu("g", "Bash", {"command": "grep -r SECRETWORD /secret/path"}), tr("g", {"stdout": "SECRETOUT"}), tu("m", "mcp__srv__tool", {"q": 1}), tr("m", {"r": 1})])
        b = io.StringIO()
        with contextlib.redirect_stdout(b):
            R.main([self.d])
        for bad in ("SECRET", "/secret", "srv", self.d):
            self.assertNotIn(bad, b.getvalue())
        self.assertIn("grep_r: 1 / 1", b.getvalue())

    def test_empty_dir(self):
        b = io.StringIO()
        with contextlib.redirect_stdout(b):
            self.assertEqual(R.main([self.d + "/nothing"]), 0)
        self.assertIn("sessions: 0", b.getvalue())


if __name__ == "__main__":
    unittest.main()
