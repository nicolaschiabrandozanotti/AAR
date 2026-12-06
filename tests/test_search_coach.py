import json, os, stat, subprocess, sys, tempfile, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
RUNTIME = os.path.join(HERE, "..", "plugin", "runtime")
HOOK = os.path.join(RUNTIME, "aar_hook.py")
sys.path.insert(0, RUNTIME)
import aar_hook as H  # importable without running main (replay tooling relies on it)


def keys(hits):
    return [k for k, _ in hits]


class Pure(unittest.TestCase):
    """coach_pre / coach_post are plain functions: (tool_name, tool_input[, tool_response], cwd) -> [(pattern, message)]."""

    def setUp(self):
        p = mock.patch.object(H, "run_on", lambda: True)  # these cases cover the opt-in wording; the default is in test_run_is_not_advised_by_default
        p.start()
        self.addCleanup(p.stop)

    def test_run_is_not_advised_by_default(self):
        out = "l\n" * 5
        with mock.patch.object(H, "run_on", lambda: False):
            for c in ("pytest -q | tail -5", "find . -name x | head -5", "rg -r X foo . | head -n 5"):
                m = self.msg(H.coach_post("Bash", {"command": c}, out))
                self.assertNotIn("aar run", m, c)
                self.assertIn("aar q", m, c)

    def pre(self, cmd, cwd=None):
        return keys(H.coach_pre("Bash", {"command": cmd}, cwd))

    def test_recursive_grep(self):
        for c in ("grep -rn foo .", "grep -R foo src", "grep -nr foo .", "grep --recursive foo .", "sudo grep -r foo /etc"):
            self.assertIn("grep_r", self.pre(c), c)
        for c in ("grep -rl foo .", "grep -rc foo .", "grep -r -m1 foo .", "grep -rm 3 foo .", "grep -r foo . | wc -l",
                  "grep -r foo . | head -5", "grep -rq foo .", "grep foo file.txt", "git grep -n foo", "rg foo", "grep --files-with-matches -r foo .",
                  "grep -r --max-count=2 foo ."):
            self.assertNotIn("grep_r", self.pre(c), c)

    def test_big_cat(self):
        d = tempfile.mkdtemp()
        open(os.path.join(d, "big.log"), "w").write("x" * 70000)
        open(os.path.join(d, "small.log"), "w").write("x" * 100)
        self.assertEqual(self.pre("cat big.log", d), ["cat_big"])
        self.assertEqual(self.pre(f"cat {d}/big.log", "/nonexistent"), ["cat_big"])
        for c in ("cat small.log", "cat big.log | grep x", "cat big.log > out.txt", "cat missing.log", "cat > big.log"):
            self.assertEqual(self.pre(c, d), [], c)

    def test_find_root(self):
        for c in ("find / -name '*.py'", "find ~ -type f", "find ~/ -name x", "find $HOME -name x", "find / -type f | wc -l"):
            self.assertIn("find_root", self.pre(c), c)
        for c in ("find / -maxdepth 2 -name x", "find . -name x", "find /tmp/x -name y", "find src -type f"):
            self.assertNotIn("find_root", self.pre(c), c)

    def test_pipe_head_is_not_a_pre_rule(self):
        for c in ("grep foo f | head", "pytest -q | tail -5", "set -o pipefail; grep foo f | head -3"):
            self.assertEqual(self.pre(c), [], c)

    def post_cut(self, cmd, n_lines, **kw):
        return keys(H.coach_post("Bash", {"command": cmd}, {"stdout": "".join(f"l{i}\n" for i in range(n_lines)), **kw}))

    def test_pipe_head_post_when_output_is_cut(self):
        for c, n in (("grep -rn foo . | head -n 20", 20), ("grep foo f | head -20", 20), ("pytest -q | tail -n5", 5),
                     ("find . -name x | head -3", 3), ("git grep foo | head -n 10", 10), ("ls -R | head -4", 4),
                     ("python -m pytest tests 2>&1 | tail -5", 5), ("npm test | tail -n 8", 8), ("grep foo f | sort | head -2", 2)):
            self.assertEqual(self.post_cut(c, n), ["pipe_head"], c)
        msg = H.coach_post("Bash", {"command": "grep foo f | head -7"}, "l\n" * 7)[0][1]
        self.assertIn("output was cut at 7 lines and the exit code of the left side is hidden", msg)
        self.assertIn("set -o pipefail", msg)

    def test_pipe_head_post_no_trigger(self):
        self.assertEqual(self.post_cut("grep foo f | head -20", 19), [])          # fewer lines: not truncated
        self.assertEqual(self.post_cut("grep foo f | head -20", 21), [])
        self.assertEqual(self.post_cut("set -o pipefail; grep foo f | head -20", 20), [])
        self.assertEqual(self.post_cut("ls | head -5", 5), [])                    # not a search/test left side
        self.assertEqual(self.post_cut("cat f | head -5", 5), [])
        self.assertEqual(self.post_cut("grep foo f | head", 10), [])              # no explicit N
        self.assertEqual(self.post_cut("grep foo f | head -n +5", 5), [])
        self.assertEqual(self.post_cut("grep foo f", 5), [])
        self.assertEqual(self.post_cut("grep foo f; echo a | head -2", 2), [])    # left side is another pipeline
        self.assertEqual(self.post_cut("cat <<EOF\ngrep x | head -2\nEOF", 2), [])

    def msg(self, hits):
        return hits[0][1]

    def test_grep_r_names_the_concrete_aar_q_command(self):
        m = lambda c: self.msg(H.coach_pre("Bash", {"command": c}, None))  # noqa: E731
        self.assertIn("`aar q grep foo`", m("grep -rn foo ."))
        self.assertIn("`aar q grep -i -w foo src`", m("grep -rniw foo src"))
        self.assertIn("`aar q grep -F 'a b' src lib`", m("fgrep -r 'a b' src lib"))
        self.assertIn("`aar q grep --glob '*.py' foo`", m("grep -r --include='*.py' foo ."))
        self.assertIn("`aar q grep 'a|b' src`", m("egrep -rn 'a|b' src"))
        # not safely derivable -> generic form, never a wrong command
        for c in ("grep -rn 'a|b' src", "grep -r -e foo .", "grep -rn -A2 foo .", "grep -r --exclude-dir=x foo ."):
            self.assertIn("`aar q grep PATTERN [PATH]`", m(c), c)

    def test_wrong_commands_are_never_derived(self):
        post = lambda c: self.msg(H.coach_post("Bash", {"command": c + " | head -n 2"}, "l\n" * 2))  # noqa: E731
        generic = "`aar q grep PATTERN [PATH]` (searches) or `aar run -- CMD`"
        for c in ("rg -r X foo .", "rg -s foo", "rg -I foo", "rg -g '*.py' foo", "rg --max-count 3 foo", "rg --glob '!x' foo", "rg --glob=!x foo",
                  "git grep foo HEAD", "git grep foo HEAD~1 -- src"):
            self.assertIn(generic, post(c), c)
        self.assertIn("`aar q grep -i foo src`", post("rg -n -i foo src"))
        self.assertIn("`aar q grep --glob '*.py' foo`", post("rg --glob=*.py foo"))
        d = tempfile.mkdtemp()
        os.mkdir(os.path.join(d, "src"))
        self.assertIn("`aar q grep foo src`", self.msg(H.coach_pre("Bash", {"command": "grep -rn foo src"}, d)))

    def test_pattern_with_placeholder_text_is_not_rewritten(self):
        m = self.msg(H.coach_pre("Bash", {"command": "egrep -rn 'a{n}b{q}' ."}, None))
        self.assertIn("`aar q grep 'a{n}b{q}'`", m)
        m = self.msg(H.coach_post("Bash", {"command": "egrep -rn 'a{n}b' . | head -3"}, "l\n" * 3))
        self.assertIn("cut at 3 lines", m)
        self.assertIn("`aar q grep 'a{n}b'`", m)

    def test_quoting_and_dash_globs(self):
        d = tempfile.mkdtemp()
        with open(os.path.join(d, "big file.log"), "w") as f:
            f.write("x" * 70000)
        m = self.msg(H.coach_pre("Bash", {"command": "cat 'big file.log'"}, d))
        self.assertIn("`aar q range 'big file.log' 1 120` (`aar q outline 'big file.log'` first for code)", m)
        self.assertIn("`aar q files --glob=-x`", self.msg(H.coach_pre("Bash", {"command": "find / -name -x"})))
        self.assertIn("`aar q grep --glob=-x foo`", self.msg(H.coach_pre("Bash", {"command": "grep -r --include=-x foo ."})))

    def test_other_advisories_name_commands(self):
        d = tempfile.mkdtemp()
        with open(os.path.join(d, "big.log"), "w") as f:
            f.write("x" * 70000)
        self.assertIn("`aar q range big.log 1 120` (`aar q outline big.log` first for code)", self.msg(H.coach_pre("Bash", {"command": "cat big.log"}, d)))
        self.assertIn("`aar q files --glob '*.py'`", self.msg(H.coach_pre("Bash", {"command": "find / -name '*.py'"})))
        self.assertIn("`aar q files --glob '*.ext'`", self.msg(H.coach_pre("Bash", {"command": "find / -type f"})))
        out = "l\n" * 5
        self.assertIn("`aar run -- pytest -q`", self.msg(H.coach_post("Bash", {"command": "pytest -q | tail -5"}, out)))
        self.assertIn("`aar run -- python -m pytest tests`", self.msg(H.coach_post("Bash", {"command": "python -m pytest tests | tail -5"}, out)))
        self.assertIn("`aar q grep 'foo bar' src`", self.msg(H.coach_post("Bash", {"command": "grep -rn 'foo bar' src | head -n 5"}, out)))
        self.assertIn("`aar q grep PATTERN [PATH]` (searches) or `aar run -- CMD`", self.msg(H.coach_post("Bash", {"command": "find . -name x | head -5"}, out)))
        self.assertIn("`aar q grep foo`", self.msg(H.coach_post("Bash", {"command": "git grep -n foo"}, "src/a.py:1: hit\n" * 2000)))
        self.assertIn("`aar q grep -i --glob '*.py' x.y src`", self.msg(H.coach_post(
            "Grep", {"pattern": "x.y", "output_mode": "content", "glob": "*.py", "-i": True, "path": "src"}, "l\n" * 250)))
        self.assertIn("`aar q grep PATTERN [PATH]`", self.msg(H.coach_post("Grep", {"pattern": "x", "output_mode": "content", "multiline": True}, "l\n" * 250)))

    def test_heredoc_and_quotes_ignored(self):
        body = "cat > x.sh <<'EOF'\ngrep -r foo .\nfind / -name a\ngrep x | head\nEOF"
        self.assertEqual(self.pre(body), [])
        self.assertEqual(self.pre("cat <<-EOF\n\tgrep -r foo .\n\tEOF\necho done"), [])
        self.assertEqual(self.pre('echo "grep -r foo . | head"'), [])
        self.assertEqual(self.pre("git commit -m 'find / -name x'"), [])
        # the command after the heredoc still counts
        self.assertIn("grep_r", self.pre("cat <<EOF\nhi\nEOF\ngrep -r foo ."))

    def test_non_bash_and_garbage(self):
        self.assertEqual(H.coach_pre("Read", {"file_path": "/x"}, None), [])
        self.assertEqual(H.coach_pre("Bash", None, None), [])
        self.assertEqual(H.coach_pre("Bash", {"command": 5}, None), [])
        self.assertEqual(H.coach_post("Bash", {"command": "grep -r x ."}, None), [])

    def test_post_read(self):
        big = {"type": "text", "file": {"filePath": "/x", "content": "a\n" * 10, "numLines": 1600, "totalLines": 1600}}
        self.assertEqual(keys(H.coach_post("Read", {"file_path": "/x"}, big)), ["read_big"])
        self.assertEqual(keys(H.coach_post("Read", {"file_path": "/x"}, "l\n" * 1600)), ["read_big"])
        self.assertEqual(H.coach_post("Read", {"file_path": "/x", "limit": 2000}, big), [])
        self.assertEqual(H.coach_post("Read", {"file_path": "/x", "offset": 1}, big), [])
        small = {"file": {"content": "a\n" * 10, "numLines": 1500}}
        self.assertEqual(H.coach_post("Read", {"file_path": "/x"}, small), [])
        self.assertEqual(H.coach_post("Read", {"file_path": "/x"}, None), [])

    def test_post_grep_content(self):
        r = {"mode": "content", "numLines": 250, "content": "l\n" * 250}
        self.assertEqual(keys(H.coach_post("Grep", {"pattern": "x", "output_mode": "content"}, r)), ["grep_content"])
        self.assertEqual(H.coach_post("Grep", {"pattern": "x", "output_mode": "content"}, {"numLines": 200, "content": ""}), [])
        self.assertEqual(H.coach_post("Grep", {"pattern": "x"}, r), [])
        self.assertEqual(H.coach_post("Grep", {"pattern": "x", "output_mode": "files_with_matches"}, r), [])
        self.assertEqual(keys(H.coach_post("Grep", {"pattern": "x", "output_mode": "content"}, "l\n" * 250)), ["grep_content"])

    def test_post_bash_search_output(self):
        big = {"stdout": "src/a.py:1: hit\n" * 2000, "stderr": ""}
        self.assertEqual(keys(H.coach_post("Bash", {"command": "grep -rn foo ."}, big)), ["bash_big"])
        self.assertEqual(keys(H.coach_post("Bash", {"command": "git grep -n foo"}, big)), ["bash_big"])
        self.assertEqual(H.coach_post("Bash", {"command": "make build"}, big), [])
        self.assertEqual(H.coach_post("Bash", {"command": "grep -rn foo ."}, {"stdout": "x" * 100}), [])
        self.assertEqual(H.coach_post("Bash", {"command": "cat <<EOF\ngrep -r x .\nEOF"}, big), [])


class Hook(unittest.TestCase):
    def setUp(self):
        self.r = tempfile.mkdtemp()
        self.cfgdir = tempfile.mkdtemp()
        self.bin = tempfile.mkdtemp()
        self.path = os.environ["PATH"]
        self.sid = "c1"
        self.cfg({"search_coach": {"mode": "advisory"}})

    def cfg(self, c):
        with open(os.path.join(self.r, "config.json"), "w") as f:
            json.dump(c, f)

    def test_default_config_is_advisory(self):
        """No config.json (1.1.1 default): the recursive-grep advisory fires once; `search_coach.mode off` silences it."""
        os.remove(os.path.join(self.r, "config.json"))
        o = self.pre("grep -rn TODO .")
        self.assertIn("AAR search coach", json.dumps(o))
        self.r = tempfile.mkdtemp(); self.cfg({"search_coach": {"mode": "off"}})
        self.assertIsNone(self.pre("grep -rn TODO ."))

    def fake(self, name, out):
        p = os.path.join(self.bin, name)
        with open(p, "w") as f:
            f.write(f"#!/bin/sh\necho '{out}'\n")
        os.chmod(p, 0o755)

    def hook(self, ev, **kw):
        d = {"session_id": self.sid, "cwd": self.cfgdir, "hook_event_name": ev, **kw}
        e = {**os.environ, "AAR_HOME": self.r, "CLAUDE_CONFIG_DIR": self.cfgdir, "PATH": self.bin + os.pathsep + self.path}
        p = subprocess.run([sys.executable, HOOK], input=json.dumps(d), capture_output=True, text=True, env=e)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertLessEqual(len(p.stdout.strip().splitlines()), 1, p.stdout)
        return json.loads(p.stdout)["hookSpecificOutput"] if p.stdout.strip() else None

    def pre(self, cmd, **kw):
        return self.hook("PreToolUse", tool_name="Bash", tool_input={"command": cmd}, **kw)

    def test_fires_once_per_pattern(self):
        o = self.pre("grep -rn foo .")
        self.assertIn("AAR search coach", o["additionalContext"])
        self.assertIn("`aar q grep foo`", o["additionalContext"])
        self.assertIsNone(self.pre("grep -rn bar src"))
        o = self.pre("find / -name x")  # another pattern still fires
        self.assertIn("-maxdepth", o["additionalContext"])

    def test_activation_counted_in_efficiency_counters(self):
        self.pre("grep -rn foo .")
        self.pre("grep -rn bar src")  # same pattern: not coached again, not counted again
        self.pre("find / -name x")
        with open(os.path.join(self.r, "eff.json")) as f:
            c = json.load(f)["coach"]
        self.assertEqual((c["eligible"], c["applied"]), (2, 2))

    def test_never_blocks_or_rewrites(self):
        o = self.pre("grep -rn foo .")
        self.assertNotIn("permissionDecision", o)
        self.assertNotIn("updatedInput", o)

    def test_off_mode(self):
        self.cfg({"search_coach": {"mode": "off"}})
        self.assertIsNone(self.pre("grep -rn foo ."))

    def test_subagent_also_coached(self):
        self.assertIsNotNone(self.pre("grep -rn foo .", agent_id="a1", agent_type="aar:scout"))

    def test_heredoc_body_no_trigger(self):
        self.assertIsNone(self.pre("cat > a.sh <<'EOF'\ngrep -r foo .\nEOF"))

    def test_pipe_head_post_hook(self):
        o = self.hook("PostToolUse", tool_name="Bash", tool_input={"command": "grep foo f | head -3"}, tool_response={"stdout": "a\nb\nc\n"})
        self.assertIn("cut at 3 lines", o["additionalContext"])

    def test_post_read_trigger(self):
        o = self.hook("PostToolUse", tool_name="Read", tool_input={"file_path": "/nonexistent/x"},
                      tool_response={"file": {"content": "", "numLines": 2000}})
        self.assertIn("`aar q outline /nonexistent/x` then `aar q range /nonexistent/x A B`", o["additionalContext"])

    def test_ast_grep_only_when_real(self):
        self.fake("ast-grep", "ast-grep 0.30.0")
        o = self.pre("grep -rn foo .")
        self.assertIn("ast-grep", o["additionalContext"].split("size matter).", 1)[1])

    def test_util_linux_sg_is_not_ast_grep(self):
        self.fake("sg", "sg from util-linux 2.40")
        o = self.pre("grep -rn foo .")
        self.assertNotIn("ast-grep", o["additionalContext"])

    def test_sg_that_is_ast_grep(self):
        self.fake("sg", "ast-grep 0.30.0")
        self.assertIn("ast-grep", self.pre("grep -rn foo .")["additionalContext"])

    def test_lsp_seen_mentioned(self):
        self.hook("PostToolUse", tool_name="LSP", tool_input={}, tool_response="ok")
        self.assertIn("LSP", self.pre("grep -rn foo .")["additionalContext"])

    def test_detection_cached_in_state(self):
        self.fake("ast-grep", "ast-grep 1")
        self.pre("grep -rn foo .")
        with open(os.path.join(self.r, "state", self.sid, "state.json")) as f:
            st = json.load(f)
        self.assertTrue(st["coach_tools"]["ast_grep"])

    def test_config_validation(self):
        import aarlib as A
        self.assertTrue(A.validate({"search_coach": {"mode": "block"}}))
        self.assertEqual(A.validate({"search_coach": {"mode": "off"}}), [])


if __name__ == "__main__":
    unittest.main()
