import json, os, stat, subprocess, sys, tempfile, time, unittest
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
RUNTIME = os.path.join(HERE, "..", "plugin", "runtime")
HOOK = os.path.join(RUNTIME, "aar_hook.py")
SL = os.path.join(RUNTIME, "statusline.py")
sys.path.insert(0, RUNTIME)
import aarlib as A
import aar_hook as H


class T(unittest.TestCase):
    def setUp(self):
        self.r = tempfile.mkdtemp()
        self.cfgdir = tempfile.mkdtemp()
        self.sid = "s1"
        self.cwd = self.cfgdir

    def cfg(self, c):
        with open(os.path.join(self.r, "config.json"), "w") as f:
            json.dump(c, f)

    def hook(self, ev, **kw):
        d = {"session_id": self.sid, "cwd": self.cwd, "hook_event_name": ev, **kw}
        e = {**os.environ, "AAR_HOME": self.r, "CLAUDE_CONFIG_DIR": self.cfgdir}
        p = subprocess.run([sys.executable, HOOK], input=json.dumps(d), capture_output=True, text=True, env=e)
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout)["hookSpecificOutput"] if p.stdout.strip() else None

    def post(self, cmd="make", resp="boom", tool="Bash", **kw):
        return self.hook("PostToolUse", tool_name=tool, tool_input={"command": cmd}, tool_response=resp, **kw)

    def ev(self):
        with open(os.path.join(self.r, "state", self.sid, "events.json")) as f:
            return json.load(f)

    # ---- H1
    def test_threshold_boundary_and_once(self):
        self.cfg({"loop_guard": {"mode": "advisory"}})
        self.assertIsNone(self.post())
        self.assertIsNone(self.post())
        o = self.post()
        self.assertIn("returned the same result 3 times", o["additionalContext"])
        self.assertIn("make", o["additionalContext"])
        self.assertIsNone(self.post())  # once per signature
        e = self.ev()
        self.assertEqual((e["loop_advisories"], e["loop_repeats"]), (1, 2))

    def test_default_config_is_advisory(self):
        """No config.json at all (1.1.1 default): the notice fires on the 3rd identical call; `loop_guard.mode off` silences it."""
        p = os.path.join(self.r, "config.json")
        if os.path.exists(p):
            os.remove(p)
        self.assertIsNone(self.post()); self.assertIsNone(self.post())
        self.assertIn("returned the same result 3 times", self.post()["additionalContext"])
        self.setUp(); self.cfg({"loop_guard": {"mode": "off"}})
        for _ in range(4):
            self.assertIsNone(self.post())

    def test_different_result_breaks_streak(self):
        self.post(); self.post(); self.post(resp="other")
        self.assertIsNone(self.post(resp="other"))
        self.assertIsNone(self.post(resp="boom"))

    def test_edit_epoch_breaks_streak(self):
        self.cfg({"loop_guard": {"mode": "advisory"}})
        self.post(); self.post()
        self.hook("PreToolUse", tool_name="Edit", tool_input={"file_path": "/tmp/zz"})
        self.assertIsNone(self.post())
        self.assertIsNone(self.post())
        self.assertIsNotNone(self.post())

    def test_failure_path_and_subagent_keys(self):
        self.cfg({"loop_guard": {"mode": "advisory"}})
        for _ in range(2):
            self.hook("PostToolUseFailure", tool_name="Bash", tool_input={"command": "x"}, error="nope")
        # a subagent has its own state
        self.assertIsNone(self.hook("PostToolUseFailure", tool_name="Bash", tool_input={"command": "x"}, error="nope", agent_id="a1"))
        o = self.hook("PostToolUseFailure", tool_name="Bash", tool_input={"command": "x"}, error="nope")
        self.assertIn("same result 3 times", o["additionalContext"])

    def test_record_and_off_modes(self):
        self.cfg({"loop_guard": {"mode": "record"}})
        for _ in range(4):
            self.assertIsNone(self.post())
        self.assertEqual(self.ev()["loop_repeats"], 2)
        self.assertNotIn("loop_advisories", self.ev())
        self.r = tempfile.mkdtemp(); self.cfg({"loop_guard": {"mode": "off"}})
        for _ in range(4):
            self.assertIsNone(self.post())
        self.assertFalse(os.path.exists(os.path.join(self.r, "state", self.sid, "loop.json")))

    def test_threshold_config(self):
        self.cfg({"loop_guard": {"mode": "advisory", "threshold": 2}})
        self.post()
        self.assertIsNotNone(self.post())

    def read(self, f, **kw):
        return self.hook("PostToolUse", tool_name="Read", tool_input={"file_path": f}, tool_response={"file": f, "n": time.time()}, **kw)

    def test_dup_reads(self):
        self.cfg({"loop_guard": {"mode": "advisory"}})
        f = os.path.join(self.cwd, "a.txt")
        open(f, "w").write("x")
        self.assertIsNone(self.read(f))
        self.assertIsNone(self.read(f))  # 1st duplicate
        o = self.read(f)                 # 2nd duplicate
        self.assertIn("already read unchanged", o["additionalContext"])
        self.assertIsNone(self.read(f))
        self.assertEqual(self.ev()["dup_reads"], 3)

    def test_dup_read_changed_mtime_not_counted(self):
        self.cfg({"loop_guard": {"mode": "advisory"}})
        f = os.path.join(self.cwd, "a.txt")
        open(f, "w").write("x")
        self.read(f); self.read(f)
        os.utime(f, (1, 1))
        self.assertIsNone(self.read(f))
        self.assertEqual(self.ev()["dup_reads"], 1)

    def test_postcompact_resets_reads(self):
        self.cfg({"loop_guard": {"mode": "advisory"}})
        f = os.path.join(self.cwd, "a.txt")
        open(f, "w").write("x")
        self.read(f); self.read(f)
        self.hook("PostCompact", compact_summary="s")
        self.assertIsNone(self.read(f))
        self.assertEqual(self.ev()["dup_reads"], 1)

    def test_signatures_bounded(self):
        self.cfg({"loop_guard": {"mode": "advisory"}})
        for i in range(210):
            self.post(cmd=f"c{i}", resp="r")
        with open(os.path.join(self.r, "state", self.sid, "loop.json")) as f:
            self.assertEqual(len(json.load(f)["main"]["sigs"]), 200)

    # ---- H2
    def bash_resp(self, so, **extra):
        return {"stdout": so, "stderr": "E", "interrupted": False, "exitCode": 2, **extra}

    def filt(self, so, **extra):
        return self.post(resp=self.bash_resp(so, **extra))

    def big(self):
        ls = [f"line {i}" for i in range(2000)]
        ls[1000] = "src/app.py:42: ERROR something broke"
        return "\n".join(ls) + "\n"

    def test_filter_off_by_default(self):
        self.assertIsNone(self.filt(self.big()))

    def test_unknown_shapes_untouched(self):
        self.cfg({"output_filter": {"enabled": True}})
        self.assertNotIn('updatedToolOutput', self.post(resp="a" * 50000) or {})
        self.assertNotIn('updatedToolOutput', self.post(resp={"stdout": 5}) or {})
        self.assertNotIn('updatedToolOutput', self.post(resp={"content": "x" * 50000}) or {})
        self.assertNotIn('updatedToolOutput', self.post(resp=None, tool="Read") or {})

    def test_json_minify(self):
        self.cfg({"output_filter": {"enabled": True}})
        v = {"a": [1, 2.5, None, True], "é": "ünï ☃", "n": {"k": 1e-7, "z": None}}
        so = json.dumps([v] * 120, indent=4, ensure_ascii=False)
        self.assertGreater(len(so.encode()), 16000)
        o = self.filt(so)
        new = o["updatedToolOutput"]
        self.assertEqual(json.loads(new["stdout"]), [v] * 120)
        self.assertEqual((new["stderr"], new["exitCode"], new["interrupted"]), ("E", 2, False))
        self.assertFalse(os.path.exists(os.path.join(self.r, "raw")))
        self.assertEqual(self.ev()["output_filter_applied"], 1)
        self.assertGreater(self.ev()["output_filter_bytes_saved"], 0)

    def test_json_rows_become_toon_and_eff_counters(self):
        self.cfg({"output_filter": {"enabled": True}})
        rows = [{"id": i, "name": "user %d" % i, "ok": i % 2 == 0, "score": i * 1.5, "note": None} for i in range(400)]
        so = json.dumps(rows, indent=2)
        o = self.filt(so)["updatedToolOutput"]
        sys.path.insert(0, RUNTIME)
        import serialize
        first, _, body = o["stdout"].partition("\n")
        self.assertTrue(first.startswith("[aar fmt: TOON"))
        self.assertEqual(serialize.toon_dec(body), rows)
        self.assertLess(len(o["stdout"]), len(so) * 0.5)
        with open(os.path.join(self.r, "eff.json")) as f:
            e = json.load(f)["output_filter"]
        self.assertEqual((e["eligible"], e["applied"]), (1, 1))
        self.cfg({"output_filter": {"enabled": True}, "serialization": {"toon": False}})
        self.assertEqual(json.loads(self.filt(so)["updatedToolOutput"]["stdout"]), rows)

    def test_json_number_text_and_duplicates_not_minified(self):
        self.cfg({"output_filter": {"enabled": True}})
        pad = '"p": [' + ",\n".join(["1"] * 3000) + "]"
        for tok in ("1e999", "1.00000000000000000001", "0.10", "-0.0", "-0", "1E5"):
            so = '{\n  "x": %s,\n  %s\n}' % (tok, pad)
            self.assertNotIn("updatedToolOutput", self.filt(so) or {}, tok)
        so = '{\n  "a": 1,\n  "a": 2,\n  %s\n}' % pad
        self.assertNotIn("updatedToolOutput", self.filt(so) or {})
        self.assertNotIn("updatedToolOutput", self.filt('{"x": NaN,\n %s}' % pad) or {})

    def test_json_below_min_bytes_untouched(self):
        self.cfg({"output_filter": {"enabled": True}})
        self.assertNotIn("updatedToolOutput", self.filt(json.dumps({"a": 1}, indent=4)) or {})

    def test_long_line_is_fast(self):
        self.cfg({"output_filter": {"enabled": True}})
        so = "\n".join(["ok"] * 60 + ["a" * 200000] + ["ok"] * 300)
        t = time.time()
        o = self.filt(so)
        self.assertLess(time.time() - t, 1.5)  # includes interpreter start
        src = open(HOOK).read().split("\nif __name__ == \"__main__\":")[0]
        ns = {"__name__": "hk", "__file__": HOOK}
        exec(compile(src, HOOK, "exec"), ns)
        t = time.time()
        ns["lossy"](so, 40, 60)
        self.assertLess(time.time() - t, 0.5)
        self.assertIn("updatedToolOutput", o)

    def test_raw_dir_modes_and_no_raw_without_gain(self):
        self.cfg({"output_filter": {"enabled": True}})
        self.assertIsNone(self.filt("\n".join(f"error {i}" for i in range(1000))))
        self.assertFalse(os.path.exists(os.path.join(self.r, "raw")))
        self.filt(self.big())
        self.assertEqual(stat.S_IMODE(os.stat(os.path.join(self.r, "raw")).st_mode), 0o700)

    def test_loop_json_corrupt_and_subagent_stop(self):
        self.cfg({"loop_guard": {"mode": "advisory"}})
        sd = os.path.join(self.r, "state", self.sid)
        os.makedirs(sd)
        open(os.path.join(sd, "loop.json"), "w").write(json.dumps({"main": "x", "_epoch": "y"}))
        self.post(); self.post()
        self.assertIsNotNone(self.post())
        self.post(agent_id="a1")
        with open(os.path.join(sd, "loop.json")) as f:
            self.assertIn("a1", json.load(f))
        self.hook("SubagentStop", agent_id="a1", agent_type="x", last_assistant_message="status: PASS")
        with open(os.path.join(sd, "loop.json")) as f:
            self.assertNotIn("a1", json.load(f))

    def test_single_merged_json_with_note_and_update(self):
        self.cfg({"output_filter": {"enabled": True}, "loop_guard": {"mode": "advisory"}})
        so = self.big()
        for _ in range(2):
            self.filt(so)
        d = {"session_id": self.sid, "cwd": self.cwd, "hook_event_name": "PostToolUse", "tool_name": "Bash",
             "tool_input": {"command": "make"}, "tool_response": self.bash_resp(so)}
        e = {**os.environ, "AAR_HOME": self.r, "CLAUDE_CONFIG_DIR": self.cfgdir}
        p = subprocess.run([sys.executable, HOOK], input=json.dumps(d), capture_output=True, text=True, env=e)
        o = json.loads(p.stdout)["hookSpecificOutput"]  # a second object would make this raise
        self.assertIn("loop guard", o["additionalContext"])
        self.assertIn("updatedToolOutput", o)
        self.assertEqual(len(p.stdout.strip().splitlines()), 1)

    def test_lossy(self):
        self.cfg({"output_filter": {"enabled": True}})
        so = self.big() + "\n".join(["same"] * 500) + "\nlast line\n"
        o = self.filt(so)
        new = o["updatedToolOutput"]["stdout"]
        self.assertIn("src/app.py:42: ERROR something broke", new)
        self.assertIn("line 999", new)  # context line
        self.assertIn("same  [x", new)
        self.assertIn("last line", new)
        self.assertIn("lines elided", new)
        self.assertLess(len(new), len(so) * 0.8)
        self.assertEqual(o["updatedToolOutput"]["exitCode"], 2)
        path = new.rsplit("saved at ", 1)[1].split(" — ")[0]
        self.assertEqual(open(path).read(), so)
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(os.path.dirname(path)).st_mode), 0o700)

    def test_retention_purge(self):
        self.cfg({"output_filter": {"enabled": True}})
        new = self.filt(self.big())["updatedToolOutput"]["stdout"]
        path = new.rsplit("saved at ", 1)[1].split(" — ")[0]
        os.utime(path, (1, 1))
        self.hook("SessionStart", source="startup")
        self.assertFalse(os.path.exists(path))

    def test_save_failure_no_filter(self):
        self.cfg({"output_filter": {"enabled": True}})
        open(os.path.join(self.r, "raw"), "w").write("a file, not a dir")
        self.assertIsNone(self.filt(self.big()))

    def test_small_gain_no_filter(self):
        self.cfg({"output_filter": {"enabled": True}})
        so = "\n".join(f"error {i}" for i in range(1000))  # every line matches: nothing to drop
        self.assertIsNone(self.filt(so))

    def test_below_min_bytes(self):
        self.cfg({"output_filter": {"enabled": True, "min_bytes": 10_000_000}})
        self.assertIsNone(self.filt(self.big()))

    # ---- H3
    def transcript(self, age, one_h=True, tok=200000, req=None, cc0=False):
        ts = (datetime.now(timezone.utc) - timedelta(seconds=age)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        cc = {"ephemeral_1h_input_tokens": 10, "ephemeral_5m_input_tokens": 0} if one_h else {"ephemeral_1h_input_tokens": 0, "ephemeral_5m_input_tokens": 10}
        if cc0:
            cc = {"ephemeral_1h_input_tokens": 0, "ephemeral_5m_input_tokens": 0}
        p = os.path.join(self.cwd, "t.jsonl")
        with open(p, "w") as f:
            f.write(json.dumps({"type": "assistant", "timestamp": ts, **({"promptCacheRequested": req} if req else {}), "message": {"usage": {
                "input_tokens": 1, "cache_read_input_tokens": tok, "cache_creation_input_tokens": 10, "cache_creation": cc}}}) + "\n")
        return p

    def prompt(self, tp):
        return self.hook("UserPromptSubmit", prompt="hi", transcript_path=tp)

    def test_cold_notice(self):
        o = self.prompt(self.transcript(3700))
        self.assertIn("CACHE cold: idle 61 min > TTL 60 min", o["additionalContext"])
        self.assertIn("[ESTIMATE; a prefix shared with other sessions may still be cached]", o["additionalContext"])
        self.assertIn("this request re-writes up to", o["additionalContext"])
        self.assertNotIn("cheaper", o["additionalContext"])
        o = self.prompt(self.transcript(3700)) if False else self.prompt(os.path.join(self.cwd, "t.jsonl"))
        self.assertTrue(o is None or "CACHE cold" not in o["additionalContext"])  # once per gap

    def test_cold_boundaries(self):
        for age, one_h, tok, want in ((3500, True, 200000, False), (400, False, 200000, True), (200, False, 200000, False),
                                      (3700, True, 1000, False)):
            self.r = tempfile.mkdtemp()
            o = self.prompt(self.transcript(age, one_h, tok))
            self.assertEqual(bool(o and "CACHE cold" in o["additionalContext"]), want, (age, one_h, tok))

    def test_cold_prompt_cache_requested_pure_read(self):
        o = self.prompt(self.transcript(3700, req="1h", cc0=True))
        self.assertIn("TTL 60 min", o["additionalContext"])
        self.r = tempfile.mkdtemp()
        o = self.prompt(self.transcript(400, req="5m", cc0=True))
        self.assertIn("TTL 5 min", o["additionalContext"])
        self.r = tempfile.mkdtemp()  # nothing known: skip
        o = self.prompt(self.transcript(3700, cc0=True))
        self.assertTrue(o is None or "CACHE cold" not in o["additionalContext"])

    def test_loop_guard_ignores_agent_tools(self):
        self.cfg({"loop_guard": {"mode": "advisory"}})
        for tool in ("Agent", "Task", "SendMessage"):
            for _ in range(4):
                o = self.post(tool=tool)
                self.assertTrue(o is None or "loop guard" not in o["additionalContext"])

    def test_volatile_duration_ignored(self):
        self.cfg({"loop_guard": {"mode": "advisory"}})
        for ms in (5, 7, 9):
            o = self.post(tool="Glob", resp={"filenames": ["a", "b", "c"], "numFiles": 3, "durationMs": ms})
        self.assertIn("same result 3 times", o["additionalContext"])

    def test_agent_keys_capped(self):
        self.cfg({"loop_guard": {"mode": "advisory"}})
        for i in range(30):
            self.post(agent_id=f"a{i}")
        self.post()
        with open(os.path.join(self.r, "state", self.sid, "loop.json")) as f:
            L = json.load(f)
        ks = [k for k in L if k != "_epoch"]
        self.assertLessEqual(len(ks), 20)
        self.assertIn("main", ks)
        self.assertIn("a29", ks)

    def test_cold_off(self):
        self.cfg({"cache": {"cold_notice": False}})
        o = self.prompt(self.transcript(3700))
        self.assertTrue(o is None or "CACHE cold" not in o["additionalContext"])

    # ---- H4
    def test_statusline_persists_rate_limits(self):
        def run(rl):
            d = {"session_id": "ok1", "context_window": {"used_percentage": 10, "current_usage": {"input_tokens": 1000}}}
            if rl:
                d["rate_limits"] = rl
            subprocess.run([sys.executable, SL], input=json.dumps(d), capture_output=True, text=True,
                           env={**os.environ, "AAR_HOME": self.r, "CLAUDE_CONFIG_DIR": self.cfgdir}, check=True)
            with open(os.path.join(self.r, "state", "ok1", "ctx.json")) as f:
                return json.load(f)
        c = run({"five_hour": {"used_percentage": 12.5, "resets_at": 1234}, "seven_day": {"used_percentage": 3}})
        self.assertEqual(c["rate_limits"], {"five_hour": {"used_percentage": 12.5, "resets_at": 1234}, "seven_day": {"used_percentage": 3}})
        self.assertEqual(run(None)["rate_limits"]["five_hour"]["used_percentage"], 12.5)

    # ---- A2: Bash edit epoch, heredoc/quote-aware bash_targets
    def test_bash_write_bumps_epoch(self):
        self.cfg({"loop_guard": {"mode": "advisory"}})
        self.post(); self.post()
        self.post(cmd="echo hi > out.txt")           # a write: new epoch
        self.assertIsNone(self.post())               # streak restarted (1)
        self.assertIsNone(self.post())               # (2)
        self.assertIsNotNone(self.post())            # (3)

    def test_bash_non_write_keeps_epoch(self):
        self.cfg({"loop_guard": {"mode": "advisory"}})
        for c in ("make 2>/dev/null", "grep -E 'a|b' f", "git commit -m 'a > b'"):
            self.r = tempfile.mkdtemp(); self.cfg({"loop_guard": {"mode": "advisory"}})
            self.post(cmd=c); self.post(cmd=c)
            self.assertIsNotNone(self.post(cmd=c), c)

    def test_heredoc_body_is_not_a_redirect(self):
        self.cfg({"loop_guard": {"mode": "advisory"}})
        cmd = "python3 - <<'PY'\nd = 4\nif d>3:\n    print('big')\nPY"
        self.assertEqual(H.bash_targets(cmd), [])
        self.post(cmd=cmd); self.post(cmd=cmd)
        self.assertIsNotNone(self.post(cmd=cmd))     # no phantom edit between the calls

    def test_bash_targets_heredoc_quotes(self):
        self.assertEqual(H.bash_targets("cat > a.py <<EOF\nx > y.py\nEOF"), [("a.py", True, "redirect")])
        self.assertEqual(H.bash_targets("cat <<-X\n\tsed -i s/a/b/ z.py\n\tX\n"), [])
        self.assertEqual(H.bash_targets("echo 'a > b.py; rm c.py'"), [])
        self.assertEqual(H.bash_targets('echo "x" > "o.py"'), [("o.py", True, "redirect")])
        self.assertEqual(H.bash_targets("rm a.py && echo ok"), [("a.py", False, "rm")])
        self.assertEqual(H.bash_targets("cat <<EOF\nx\nEOF\nrm b.py"), [("b.py", False, "rm")])

    def test_arithmetic_shift_is_not_a_heredoc(self):
        self.assertEqual(H.bash_targets("x=$((1<<4))\necho hi > a.py"), [("a.py", True, "redirect")])
        self.assertEqual(H.bash_targets("echo $(( 1 <<4 )) > b.py"), [("b.py", True, "redirect")])
        self.assertEqual(H.bash_targets("cat > a.py <<EOF\nx\nEOF\nrm b.py"), [("a.py", True, "redirect"), ("b.py", False, "rm")])

    def test_loop_step_pure(self):
        L = {}
        for i in range(3):
            r = H.loop_step(L, "main", "Bash", {"command": "x"}, "boom")
        self.assertEqual([k for k, _ in r], ["loop_repeat", "loop_advisory"])
        self.assertEqual(H.loop_step(L, "main", "Bash", {"command": "x"}, "boom"), [("loop_repeat", "")])
        self.assertTrue(H.edit_epoch_bump(L, "Bash", {"command": "echo a > b"}))
        self.assertFalse(H.edit_epoch_bump(L, "Bash", {"command": "ls"}))
        self.assertEqual(H.loop_step(L, "main", "Bash", {"command": "x"}, "boom"), [])
        f = {"p": [1, 1]}
        for n in range(3):
            r = H.loop_step(L, "main", "Read", {"file_path": "/x"}, "t", statf=lambda p: f["p"])
        self.assertEqual([k for k, _ in r][-2:], ["dup_read", "dup_read_advisory"])

    def test_loop_step_ignores_bash_description(self):
        L = {}
        cmd = "bash -c 'echo boom >&2; exit 3'"
        outs = [H.loop_step(L, "main", "Bash", {"command": cmd, "description": f"attempt {n}"}, None, error="Exit code 3\nboom") for n in (1, 2, 3)]
        self.assertNotIn("loop_advisory", [k for k, _ in outs[0]])
        self.assertNotIn("loop_advisory", [k for k, _ in outs[1]])
        self.assertIn("loop_advisory", [k for k, _ in outs[2]])
        L2 = {}
        a = H.loop_step(L2, "main", "Bash", {"command": "echo 1"}, None, error="boom")
        b = H.loop_step(L2, "main", "Bash", {"command": "echo 2"}, None, error="boom")
        self.assertEqual(a + b, [])

    # ---- A8: loop.json overhead
    def test_loop_json_only_for_handled_tools(self):
        self.cfg({"loop_guard": {"mode": "advisory"}})
        sd = os.path.join(self.r, "state", self.sid)
        self.hook("PostToolUse", tool_name="LSP", tool_input={}, tool_response="ok")
        self.hook("PreToolUse", tool_name="Bash", tool_input={"command": "ls"})
        self.hook("PreToolUse", tool_name="Agent", tool_input={"subagent_type": "aar:scout"})
        self.assertFalse(os.path.exists(os.path.join(sd, "loop.json")))
        self.assertFalse(H.loop_handles("PreToolUse", "Bash"))
        self.assertTrue(H.loop_handles("PostToolUse", "mcp__x__y"))
        self.post()
        self.assertTrue(os.path.exists(os.path.join(sd, "loop.json")))

    def test_loop_json_full_state_is_fast(self):
        sd = os.path.join(self.r, "state", self.sid)
        os.makedirs(sd)
        L = {"_epoch": 5}
        for a in range(20):
            L["main" if a == 0 else f"a{a}"] = {"sigs": {f"{a:02d}{i:014d}": ["0" * 16, 5, 1, 0] for i in range(200)},
                                              "reads": {f"/p/{i}|None|None": [1, 2, 0, 0] for i in range(200)}}
        with open(os.path.join(sd, "loop.json"), "w") as f:
            json.dump(L, f)
        self.post()  # warm-up (file cache)
        best = 1e9
        for i in range(5):
            t = time.perf_counter()
            self.post(cmd=f"c{i}")
            best = min(best, time.perf_counter() - t)
        print(f"\n[A8] hook invocation with full loop.json (20 agents x 200 sigs): {best * 1000:.0f} ms (best of 5, includes interpreter start)")
        self.assertLess(best, 0.150)

    # ---- A7: output filter hardening
    def bigger(self, tag, n=20000):
        ls = [f"{tag} line {i}" for i in range(n)]
        ls[n // 2] = f"src/app.py:42: ERROR {tag}"
        return "\n".join(ls) + "\n"

    def raw_files(self):
        d = os.path.join(self.r, "raw", self.sid)
        return sorted(os.listdir(d)) if os.path.isdir(d) else []

    def test_raw_cap_deletes_oldest(self):
        self.cfg({"output_filter": {"enabled": True, "raw_max_mb": 1}})
        paths = []
        for tag in "abcd":
            new = self.filt(self.bigger(tag, 40000))["updatedToolOutput"]["stdout"]
            paths.append(new.rsplit("saved at ", 1)[1].split(" — ")[0])
            time.sleep(0.02)
        self.assertTrue(os.path.exists(paths[-1]))
        self.assertFalse(os.path.exists(paths[0]))
        total = sum(os.path.getsize(os.path.join(self.r, "raw", self.sid, f)) for f in self.raw_files())
        self.assertLessEqual(total, 1024 * 1024)

    def test_single_output_over_cap_not_filtered(self):
        self.cfg({"output_filter": {"enabled": True, "raw_max_mb": 1}})
        self.assertNotIn("updatedToolOutput", self.filt(self.bigger("z", 100000)) or {})  # ~1.4 MB
        self.assertEqual(self.raw_files(), [])

    def test_write_time_purge_of_expired_in_same_session(self):
        self.cfg({"output_filter": {"enabled": True}})
        d = os.path.join(self.r, "raw", self.sid)
        os.makedirs(d)
        old = os.path.join(d, "old.txt")
        open(old, "w").close()
        os.utime(old, (1, 1))
        other = os.path.join(self.r, "raw", "other"); os.makedirs(other)
        keep = os.path.join(other, "old.txt")
        open(keep, "w").close(); os.utime(keep, (1, 1))
        self.filt(self.big())
        self.assertFalse(os.path.exists(old))
        self.assertTrue(os.path.exists(keep))  # other sessions are only purged at SessionStart

    def test_no_secrets_in_state_or_events(self):
        self.cfg({"output_filter": {"enabled": True}})
        so = self.big().replace("line 5\n", "line 5 SECRET-TOKEN-9f8e7d\n")
        so = so.replace("ERROR something broke", "ERROR SECRET-TOKEN-9f8e7d")
        self.assertIn("SECRET-TOKEN", so)
        self.filt(so)
        sd = os.path.join(self.r, "state", self.sid)
        for f in os.listdir(sd):
            self.assertNotIn("SECRET-TOKEN", open(os.path.join(sd, f)).read(), f)
        ev = self.ev()
        self.assertTrue(all(isinstance(v, int) for v in ev.values()), ev)
        raw = os.path.join(self.r, "raw", self.sid)
        self.assertIn("SECRET-TOKEN", open(os.path.join(raw, os.listdir(raw)[0])).read())  # only the raw copy holds it (0600)

    def test_concurrent_identical_outputs_do_not_corrupt(self):
        self.cfg({"output_filter": {"enabled": True}})
        so = self.big()
        d = {"session_id": self.sid, "cwd": self.cwd, "hook_event_name": "PostToolUse", "tool_name": "Bash",
             "tool_input": {"command": "make"}, "tool_response": self.bash_resp(so)}
        e = {**os.environ, "AAR_HOME": self.r, "CLAUDE_CONFIG_DIR": self.cfgdir}
        ps = [subprocess.Popen([sys.executable, HOOK], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=e) for _ in range(8)]
        outs = [p.communicate(json.dumps(d))[0] for p in ps]
        for o in outs:
            self.assertIn("updatedToolOutput", json.loads(o)["hookSpecificOutput"])
        fs = self.raw_files()
        self.assertEqual(len(fs), 1, fs)  # same output = same name; no leftover .tmp
        with open(os.path.join(self.r, "raw", self.sid, fs[0])) as f:
            self.assertEqual(f.read(), so)

    def test_config_raw_max_mb(self):
        for bad in (0, 1025, "5", True):
            self.assertTrue(A.validate({"output_filter": {"raw_max_mb": bad}}), bad)
        self.assertEqual(A.validate({"output_filter": {"raw_max_mb": 1024}}), [])
        self.assertEqual(A.load_json(os.path.join(RUNTIME, "defaults.json"), {})["output_filter"]["raw_max_mb"], 50)

    # ---- config
    def test_config_validation(self):
        bad = [{"loop_guard": {"mode": "block"}}, {"loop_guard": {"threshold": 1}}, {"loop_guard": {"threshold": 21}},
               {"output_filter": {"enabled": "yes"}}, {"output_filter": {"min_bytes": 100}}, {"output_filter": {"raw_retention_days": 366}},
               {"output_filter": {"head_lines": 0}}, {"cache": {"cold_notice": 1}}]
        for c in bad:
            self.assertTrue(A.validate(c), c)
        for c in ({"loop_guard": {"mode": "off", "threshold": 20}}, {"output_filter": {"enabled": True, "min_bytes": 4096, "raw_retention_days": 1}},
                  {"cache": {"cold_notice": False}}):
            self.assertEqual(A.validate(c), [], c)
        d = A.load_json(os.path.join(RUNTIME, "defaults.json"), {})
        self.assertEqual(A.validate({k: d[k] for k in ("loop_guard", "output_filter", "cache")}), [])
        self.assertFalse(d["output_filter"]["enabled"])

    def test_shipped_defaults_advisory_filter_off(self):
        d = A.load_json(os.path.join(RUNTIME, "defaults.json"), {})
        self.assertEqual(d["loop_guard"]["mode"], "advisory")
        self.assertEqual(d["search_coach"]["mode"], "advisory")
        self.assertFalse(d["output_filter"]["enabled"])


if __name__ == "__main__":
    unittest.main()
