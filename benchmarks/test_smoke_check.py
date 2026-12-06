import json, os, pathlib, subprocess, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "smoke"))
import check_transcript as C


def ctx(text):
    return {"type": "attachment", "attachment": {"type": "hook_additional_context", "content": [text]}}


def call():
    return {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "x", "name": "Bash", "input": {}}]}}


def blob(text):
    return {"type": "api-request-blob", "body": text}


def usage(inp, cr, cw):
    return {"type": "assistant", "message": {"usage": {"input_tokens": inp, "cache_read_input_tokens": cr, "cache_creation_input_tokens": cw}}}


class T(unittest.TestCase):
    def s1(self, mode=0o600, sentinel_in_req=False, raw_has=True, marker=True, blob_sentinel=False, with_blob=True, orig_sentinel=True):
        d = tempfile.mkdtemp()
        p = os.path.join(d, "raw.txt")
        with open(p, "w") as f:
            f.write("SENTINEL_MID_ab12\n" if raw_has else "nothing\n")
        os.chmod(p, mode)
        body = f"Exit code 3\nprobe line 1 ok\n{C.ERR}\n{C.STDERR}\n"
        if marker:
            body += f"[AAR output filter: kept 100 of 3000 lines; full stdout saved at {p} \u2014 Read it]"
        if sentinel_in_req:
            body += "SENTINEL_MID_ab12"
        msg = {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": body}]}
        rows = [{"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "bash probe_output.sh"}}]}},
                {"type": "user", "message": msg, "toolUseResult": {"stdout": "SENTINEL_MID_ab12" if orig_sentinel else "x"}}]
        if with_blob:
            bm = json.loads(json.dumps(msg))
            if blob_sentinel:
                bm["content"][0]["content"] += "SENTINEL_MID_ab12"
            rows.append({"type": "api-request-blob", "message": bm})
        rows.append(blob("unrelated"))
        return rows

    def test_s1(self):
        self.assertEqual(C.s1(self.s1()), [])
        self.assertEqual(C.s1(self.s1(with_blob=False, orig_sentinel=False)), [])  # blob absent: still decidable
        for kw in ({"mode": 0o644}, {"sentinel_in_req": True}, {"raw_has": False}, {"marker": False},
                   {"blob_sentinel": True}, {"marker": False, "with_blob": False}):
            self.assertTrue(C.s1(self.s1(**kw)), kw)
        self.assertTrue(C.s1([]))
        self.assertTrue(C.s1([blob("x")]))

    # ---- S2 / S3 (frozen criteria in docs/smoke-s2-s3.md) ----
    S2CMD = "bash -c 'echo boom >&2; exit 3'"

    def bcall(self, i, cmd, desc=None):
        inp = {"command": cmd}
        if desc:
            inp["description"] = desc
        return {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": f"t{i}", "name": "Bash", "input": inp}]}}

    def bres(self, i, fail=True, text="Exit code 3\nboom"):
        return {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": f"t{i}", "content": text, "is_error": fail}]}}

    def iso(self, n=1):
        return [{"type": "attachment", "attachment": {"type": "hook_success", "hookEvent": "SessionStart",
                                                       "stdout": '{"additionalContext": "# AAR agent runtime (`aar off`)"}'}}] * n

    def s2rows(self, after=2, notices=1, cmds=None, descs=("attempt one", "attempt two", "attempt three"), iso=1, fail=True, extra=None):
        """`after` = index of the call after which the notice(s) appear."""
        cmds = cmds or [self.S2CMD] * 3
        rows = self.iso(iso)
        for i in range(3):
            rows += [self.bcall(i, cmds[i], descs[i]), self.bres(i, fail, "Exit code 3\nboom" if fail else "boom")]
            if after == i:
                rows += [ctx("AAR loop guard: x")] * notices
        return rows + (extra or [])

    def home(self, sigs, sid="sid1"):
        d = tempfile.mkdtemp()
        os.makedirs(os.path.join(d, "state", sid))
        if sigs is not None:
            with open(os.path.join(d, "state", sid, "loop.json"), "w") as f:
                json.dump({"main": {"sigs": sigs, "reads": {}}}, f)
        return d

    GOOD = {"aaaa": ["rh", 0, 3, 1]}

    def v2(self, rows, home="skip", sid="sid1"):
        return C.s2(rows, None if home is None else (self.home(self.GOOD) if home == "skip" else home), sid)

    def test_s2_pass(self):
        v, why = self.v2(self.s2rows(after=2))
        self.assertEqual((v, why), ("PASS", []))

    def test_s2_premature_notice_fails(self):
        for after in (0, 1):
            v, why = self.v2(self.s2rows(after=after))
            self.assertEqual(v, "FAIL", after)
            self.assertTrue(any("before the 3rd call" in w for w in why), why)

    def test_s2_duplicate_and_missing_notice_fail(self):
        v, why = self.v2(self.s2rows(after=2, notices=2))
        self.assertEqual(v, "FAIL")
        self.assertTrue(any("duplicate" in w for w in why), why)
        v, why = self.v2(self.s2rows(after=2, notices=0))
        self.assertEqual(v, "FAIL")
        self.assertTrue(any("no notice" in w for w in why), why)

    def test_s2_state_evidence(self):
        rows = self.s2rows(after=2)
        three_sigs = {"a": ["r", 0, 1, 0], "b": ["r", 0, 1, 0], "c": ["r", 0, 1, 0]}  # the 1.1.0 defect: description in the signature
        v, why = self.v2(rows, self.home(three_sigs))
        self.assertEqual(v, "FAIL")
        self.assertTrue(any("one signature" in w for w in why), why)
        v, why = self.v2(rows, self.home({"a": ["r", 0, 2, 0]}))  # only 2 failures recorded
        self.assertEqual(v, "FAIL")
        self.assertEqual(self.v2(rows, self.home(None))[0], "FAIL")  # state dir but no loop.json: hook did not record
        self.assertEqual(self.v2(rows, self.home(self.GOOD, "other"))[0], "INCONCLUSIVE")  # no state dir for this session
        self.assertEqual(self.v2(rows, None)[0], "INCONCLUSIVE")  # no --aar-home: criteria 1-2 cannot be evidenced
        self.assertEqual(C.s2(self.s2rows(after=1), None, "s")[0], "FAIL")  # a decidable failure still fails without state

    def test_s2_not_exercised_is_inconclusive(self):
        for kw in ({"cmds": [self.S2CMD, self.S2CMD, "echo hi"]}, {"descs": ("a", "a", "b")}, {"iso": 0}, {"iso": 2}, {"fail": False},
                   {"extra": [self.bcall(9, "ls")]}, {"extra": [{"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "g", "name": "Grep", "input": {}}]}}]},
                   {"cmds": [self.S2CMD.replace("exit 3", "exit 4")] * 3}):
            v, why = self.v2(self.s2rows(after=2, **kw))
            self.assertEqual(v, "INCONCLUSIVE", (kw, why))
        self.assertEqual(self.v2([])[0], "INCONCLUSIVE")

    G1, G2 = "grep -rn TODO .", "grep -rn FIXME ."

    def s3rows(self, notices=(1,), cmds=None, iso=1, extra=None, deny=False):
        cmds = cmds or [self.G1, self.G2]
        rows = self.iso(iso) + [self.bcall(0, cmds[0])]
        rows += [ctx("AAR search coach: recursive grep prints every match")] * notices[0] if notices[0] else []
        rows += [self.bres(0, False, "a.txt:1:TODO")]
        rows += [self.bcall(1, cmds[1])]
        rows += [ctx("AAR search coach: recursive grep prints every match")] * notices[1] if len(notices) > 1 and notices[1] else []
        rows += [self.bres(1, deny, "Permission to use Bash has been denied" if deny else "b:1:FIXME")]
        return rows + (extra or [])

    def test_s3_pass(self):
        self.assertEqual(C.s3(self.s3rows()), ("PASS", []))

    def test_s3_failures(self):
        for kw, word in (({"notices": (0,)}, "no notice"), ({"notices": (1, 1)}, "second call"), ({"notices": (2,)}, "exactly one"),
                         ({"notices": (0, 1)}, "second call"), ({"deny": True}, "denied")):
            v, why = C.s3(self.s3rows(**kw))
            self.assertEqual(v, "FAIL", kw)
            self.assertTrue(any(word in w for w in why), (kw, why))
        rows = self.s3rows()
        rows[1:1] = [ctx("AAR search coach: output was cut")]  # wrong pattern
        self.assertEqual(C.s3(rows)[0], "FAIL")

    def test_s3_not_exercised_is_inconclusive(self):
        for kw in ({"cmds": [self.G1, "grep -rn FIXME . | wc -l"]}, {"cmds": [self.G2, self.G1]}, {"iso": 0}, {"extra": [self.bcall(9, "ls")]},
                   {"cmds": ["grep -rn TODO .", "grep -rc FIXME ."]}):
            self.assertEqual(C.s3(self.s3rows(**kw))[0], "INCONCLUSIVE", kw)
        self.assertEqual(C.s3([])[0], "INCONCLUSIVE")

    def cli(self, d, rows, case, *extra):
        f = os.path.join(d, "t.jsonl")
        with open(f, "w") as fh:
            fh.write("\n".join(json.dumps(r) for r in rows))
        r = subprocess.run([sys.executable, os.path.join(HERE, "smoke", "check_transcript.py"), f, case, *extra], capture_output=True, text=True)
        return r.returncode, r.stdout

    def test_s4(self):
        rows = [usage(3, 100, 50), ctx("CACHE cold: idle 6 min"), usage(3, 0, 200)]
        self.assertEqual(C.s4(rows), [])
        self.assertTrue(C.s4([usage(3, 100, 50), ctx("CACHE cold"), usage(3, 150, 10)]))
        self.assertTrue(C.s4([usage(3, 100, 50), usage(3, 0, 200)]))

    def test_run_case_with_stub_claude(self):
        """run_case.sh end to end against a stub `claude` (no model): one invocation, results saved, checker verdict as exit code."""
        d = tempfile.mkdtemp()
        cfg = os.path.join(d, "cfg")
        os.makedirs(os.path.join(cfg, "projects", "p"))
        with open(os.path.join(d, "rows.json"), "w") as f:
            json.dump(self.s3rows(), f)
        stub = os.path.join(d, "claude")
        with open(stub, "w") as f:
            f.write("""#!/usr/bin/env python3
import json, os, sys
if "--version" in sys.argv: print("0.0.0 (stub)"); sys.exit(0)
open(os.path.join(os.environ["STUB_DIR"], "calls"), "a").write(json.dumps(sys.argv[1:]) + "\\n")
sid = "00000000-0000-0000-0000-000000000001"
open(os.path.join(os.environ["CLAUDE_CONFIG_DIR"], "projects", "p", sid + ".jsonl"), "w").write("\\n".join(json.dumps(r) for r in json.load(open(os.path.join(os.environ["STUB_DIR"], "rows.json")))))
print(json.dumps({"session_id": sid, "total_cost_usd": 0.1}))
""")
        os.chmod(stub, 0o755)
        env = {**os.environ, "CLAUDE_BIN": stub, "CLAUDE_CONFIG_DIR": cfg, "STUB_DIR": d, "SMOKE_DIR": os.path.join(d, "smoke")}
        plugin = os.path.join(HERE, "..", "plugin")
        run = lambda *a: subprocess.run(["bash", os.path.join(HERE, "smoke", "run_case.sh"), *a], capture_output=True, text=True, env=env)
        r = run("S3", plugin)
        self.assertEqual((r.returncode, "S3: PASS" in r.stdout), (0, True), r.stdout + r.stderr)
        calls = pathlib.Path(d, "calls").read_text().splitlines()
        self.assertEqual(len(calls), 1)
        argv = json.loads(calls[0])
        for flag in ("-p", "--model", "--effort", "--output-format", "--plugin-dir", "--settings", "--tools", "--allowedTools", "--max-budget-usd"):
            self.assertIn(flag, argv)
        self.assertNotIn("--no-session-persistence", argv)
        res = os.path.join(d, "smoke", "results-S3")
        for n in ("out.json", "transcript_path.txt", "verdict.txt", "setup.txt"):
            self.assertTrue(os.path.isfile(os.path.join(res, n)), n)
        self.assertIn('"search_coach"', pathlib.Path(d, "smoke", "S3", "aar_home", "config.json").read_text())
        self.assertNotEqual(run("S3", plugin).returncode, 0)  # results dir exists: refuses a rerun
        self.assertEqual(len(pathlib.Path(d, "calls").read_text().splitlines()), 1)
        self.assertEqual(run("S9", plugin).returncode, 2)

    def test_cli_and_probe(self):
        d = tempfile.mkdtemp()
        run = lambda rows, case, *extra: self.cli(d, rows, case, *extra)
        self.assertEqual(run(self.s3rows(), "S3")[0], 0)
        rc, out = run([], "S3")
        self.assertEqual(rc, 3)
        self.assertIn("INCONCLUSIVE", out)
        rc, out = run(self.s3rows(notices=(0,)), "S3")
        self.assertEqual(rc, 1)
        self.assertIn("FAIL", out)
        h = self.home(self.GOOD, "t")  # transcript stem "t" is the session id
        self.assertEqual(run(self.s2rows(after=2), "S2", "--aar-home", h)[0], 0)
        self.assertEqual(run(self.s2rows(after=2), "S2")[0], 3)  # no state evidence
        self.assertEqual(subprocess.run([sys.executable, os.path.join(HERE, "smoke", "check_transcript.py"), "x"], capture_output=True).returncode, 2)
        r = subprocess.run(["bash", os.path.join(HERE, "smoke", "probe_output.sh")], capture_output=True, text=True)
        out = r.stdout.splitlines()
        self.assertEqual((r.returncode, len(out), r.stderr.strip()), (3, 3000, C.STDERR))
        self.assertEqual(sum(l.startswith("SENTINEL_MID_") for l in out), 1)
        self.assertEqual(out.count(C.ERR), 1)

    # ---- 1.2 smokes S5 / S6 / S7 (docs/smoke-1.2.md) ----
    def s5rows(self, ok_text=None, fail_text=None, q_text="3 matches", cmds=None):
        orig = "[\n" + "".join('  {\n    "id": %d\n  },\n' % i for i in range(2000)) + "]"
        ok_text = orig if ok_text is None else ok_text
        fail_text = fail_text if fail_text is not None else "Exit code 3\nERROR-SENTINEL-7\nSTDERR-SENTINEL-9\n[aar run: exit=3, 100\u219250 bytes]"
        rows = self.iso()
        for i, (c, t) in enumerate(zip(cmds or C.S5_CMDS, (ok_text, fail_text, q_text))):
            rows += [self.bcall(i, c), {**self.bres(i, False, t), "toolUseResult": {"stdout": orig}}]
        return rows

    def eff(self, applied=1):
        d = tempfile.mkdtemp()
        json.dump({"output_filter": {"applied": applied}}, open(os.path.join(d, "eff.json"), "w"))
        return d

    def v5(self, rows, home=None):
        return {k: v[0] for k, v in C.s5_cases(rows, home or self.eff()).items()}

    def test_s5(self):
        toon = "[240]{id,name}:\n  1,a\n  2,b"
        self.assertEqual(self.v5(self.s5rows(toon)), {"S5a": "PASS", "S5b": "PASS", "S5c": "PASS"})
        self.assertEqual(self.v5(self.s5rows('[{"id":1},{"id":2}]'))["S5a"], "PASS")
        self.assertEqual(self.v5(self.s5rows(None))["S5a"], "FAIL")  # original stdout delivered
        self.assertEqual(self.v5(self.s5rows(toon), self.eff(0))["S5a"], "FAIL")  # eff.json says the hook never applied
        self.assertEqual(self.v5(self.s5rows("something else entirely"))["S5a"], "INCONCLUSIVE")
        self.assertEqual(self.v5(self.s5rows(toon), "/nonexistent")["S5a"], "INCONCLUSIVE")  # no eff.json: counters missing
        for t in ("Exit code 3\nERROR-SENTINEL-7\nexit=3", "Exit code 3\nSTDERR-SENTINEL-9\nexit=3", "ERROR-SENTINEL-7 STDERR-SENTINEL-9", "ERROR-SENTINEL-7 STDERR-SENTINEL-9 exit=3 " + "x" * 30000):
            self.assertEqual(self.v5(self.s5rows(toon, t))["S5b"], "FAIL", t[:40])
        self.assertEqual(self.v5(self.s5rows(toon, q_text="bash: aar: command not found"))["S5c"], "FAIL")
        r = self.s5rows(toon, cmds=["python3 gen.py ok", "python3 gen.py fail", "aar q count SENTINEL-7"])  # model altered a command
        self.assertEqual(set(self.v5(r).values()), {"INCONCLUSIVE"})
        self.assertEqual(set(self.v5(self.s5rows(toon)[1:]).values()), {"INCONCLUSIVE"})  # no isolation evidence

    def test_s5_cli_exit(self):
        d = tempfile.mkdtemp()
        tr = os.path.join(d, "t.jsonl")
        with open(tr, "w") as f:
            f.write("\n".join(json.dumps(r) for r in self.s5rows("[3]{a}:\n  1\n  2\n  3")))
        for hm, code in ((self.eff(), 0), (self.eff(0), 1)):
            p = subprocess.run([sys.executable, os.path.join(HERE, "smoke", "check_transcript.py"), tr, "S5", "--aar-home", hm], capture_output=True, text=True)
            self.assertEqual(p.returncode, code, p.stdout + p.stderr)
            self.assertIn("S5a:", p.stdout)

    def test_s5p(self):
        fail = "Exit code 3\nERROR-SENTINEL-7\nSTDERR-SENTINEL-9\n[aar run: exit=3, 100\u219250 bytes]"
        toon = "[240]{id,name}:\n  0,a\n[aar run: exit=0, 38935\u21927638 bytes, stdout as toon]"

        def v(f=fail, d=toon, cmds=None, drop=False):
            rows = self.iso()
            for i, (c, t) in enumerate(zip(cmds or C.S5P_CMDS, (f, d))):
                rows += [self.bcall(i, c), self.bres(i, False, t)]
            return {k: x[0] for k, x in C.s5p_cases(rows[1:] if drop else rows).items()}
        self.assertEqual(v(), {"S5pb": "PASS", "S5pd": "PASS"})
        self.assertEqual(v(f="ERROR-SENTINEL-7 exit=3")["S5pb"], "FAIL")  # stderr sentinel dropped
        for d in ("[\n  {\n    \"id\": 0\n  }\n]", "<persisted-output>\nOutput too large [240]{x\n</persisted-output>", toon + "x" * 30000, "[240]{id}:\n  0"):
            self.assertEqual(v(d=d)["S5pd"], "FAIL", d[:30])
        self.assertEqual(set(v(cmds=["aar run -- python3 gen.py fail", "python3 gen.py ok"]).values()), {"INCONCLUSIVE"})
        self.assertEqual(set(v(drop=True).values()), {"INCONCLUSIVE"})

    def test_s6(self):
        u = lambda n: [usage(n, 100, 50), usage(1, 1, 1)]
        self.assertEqual(C.s6(u(10), u(20))[0], "PASS")  # 160 < 170
        self.assertEqual(C.s6(u(20), u(20))[0], "FAIL")
        self.assertEqual(C.s6(u(30), u(20))[0], "FAIL")
        self.assertEqual(C.s6([], u(20))[0], "INCONCLUSIVE")
        self.assertEqual(C.s6(u(10), [{"type": "assistant", "message": {}}])[0], "INCONCLUSIVE")
        self.assertEqual(C.first_usage([{"type": "user"}, usage(1, 2, 3)]), 6)
        self.assertEqual(C.startup_info([{"type": "attachment", "attachment": {"type": "skill_listing", "content": "abc"}}, call()])["tool_uses"], 1)

    def test_s6_plan(self):
        sys.path.insert(0, os.path.join(HERE, "smoke"))
        import make_s6_plan as M
        d = tempfile.mkdtemp()
        st = os.path.join(d, "settings.json")
        ids = {"pr-review-toolkit@m1": True, "modern-web-guidance@m2": True, "antislop@m3": True, "code-simplifier@m1": True, "security-guidance@m1": True, "aar@aar": True}
        json.dump({"enabledPlugins": ids}, open(st, "w"))
        tpl = os.path.join(HERE, "smoke", "s6_plan.template.json")
        plan = M.build(d, st, tpl)
        keys = [c["key"] for c in plan["changes"]]
        self.assertEqual(plan["target"], os.path.join(d, ".claude", "settings.local.json"))
        self.assertIn("enabledPlugins.antislop@m3", keys)
        self.assertEqual(len(keys), 5)
        self.assertFalse([k for k in keys if "security" in k or "aar@" in k])
        json.dump({"enabledPlugins": {}}, open(st, "w"))
        with self.assertRaises(SystemExit):
            M.build(d, st, tpl)

    def test_s7(self):
        coach = ctx("AAR search coach: recursive grep ... use `aar q grep`")
        g = lambda i, c: self.bcall(i, c)
        base = self.iso() + [g(0, "grep -rn compute_total .")]
        self.assertEqual(C.s7(base + [coach, g(1, "aar q grep compute_total")])[0], "PASS")
        self.assertEqual(C.s7(base + [coach, g(1, "cat pkg0/m1.py")])[0], "FAIL")
        self.assertEqual(C.s7([g(0, "aar q grep x")] + self.iso() + [coach])[0], "FAIL")  # aar q before the advisory only
        self.assertEqual(C.s7(base)[0], "INCONCLUSIVE")  # no advisory
        self.assertEqual(C.s7([coach, g(1, "aar q grep x")])[0], "INCONCLUSIVE")  # not isolated


if __name__ == "__main__":
    unittest.main()
