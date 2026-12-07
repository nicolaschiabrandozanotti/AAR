import contextlib, io, json, os, subprocess, sys, tempfile, unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "plugin", "runtime"))
import aarlib as A
import doctor as D
import handoff as H
import metrics as M
import statusline as SL

S1, S2, S3 = ("11111111-1111-4111-8111-11111111111%d" % i for i in (1, 2, 3))


def w(path, rows):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write("\n".join(json.dumps(r) for r in rows) + "\n")


def use(i, name, inp):
    return {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": i, "name": name, "input": inp}]}}


def res(i, text, err=False):
    return {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": i, "content": text, "is_error": err}]}}


def sh(*a, cwd=None):
    subprocess.run(a, cwd=cwd, check=True, capture_output=True)


class Base(unittest.TestCase):
    def setUp(self):
        self.d = os.path.realpath(tempfile.mkdtemp())
        self.pj, self.rt = self.d + "/p", self.d + "/rt"
        for k, v in (("AAR_PROJECTS", self.pj), ("AAR_HOME", self.rt)):
            os.environ[k] = v
            self.addCleanup(os.environ.pop, k, None)
        os.environ.pop("CLAUDE_CODE_SESSION_ID", None)
        self.addCleanup(os.environ.pop, "CLAUDE_CODE_SESSION_ID", None)
        self.cwd0 = os.getcwd()
        self.addCleanup(os.chdir, self.cwd0)

    def tr(self, cwd, sid, rows=None):
        w("%s/%s/%s.jsonl" % (self.pj, A.slug(cwd), sid), rows or [{"type": "user", "message": {"content": "x"}}])

    def cli(self, mod, argv):
        o, e = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(o), contextlib.redirect_stderr(e):
            rc = mod.main(argv)
        return rc, o.getvalue(), e.getvalue()


class SendMessage(Base):
    def test_classification_dedupe_and_corrections(self):
        rows = [use("a1", "Agent", {"subagent_type": "implementer"}), res("a1", "done"),
                use("m1", "SendMessage", {"to": "ag1"}), res("m1", json.dumps({"success": True, "resumedAgentId": "ag1"})),
                use("m2", "SendMessage", {"to": "ag2"}), res("m2", json.dumps({"success": True, "resumedAgentId": "ag2"})),
                use("m3", "SendMessage", {"to": "ag3"}), res("m3", json.dumps({"success": True, "message": "Message queued for delivery to ag3"})),
                use("m4", "SendMessage", {"to": "ag1"}), res("m4", "Permission denied", err=True),
                use("m5", "SendMessage", {"to": "ag1"}), res("m5", "not json"),
                use("m6", "SendMessage", {"to": "ag1"}), res("m6", json.dumps({"success": False})),
                res("m1", json.dumps({"success": True, "resumedAgentId": "ag1"})),  # repeated line after resume/compaction
                use("a2", "Agent", {"subagent_type": "implementer"}), res("a2", "done")]
        s = self.pj + "/proj/" + S1
        w(s + ".jsonl", rows)
        for a in ("ag1", "ag2", "ag3"):
            w("%s/subagents/agent-%s.jsonl" % (s, a), [{"type": "user"}])
        os.makedirs(self.rt + "/state/" + S1)
        w(self.rt + "/state/%s/state.json" % S1, [{"agent_status": {"ag1": "REWORK", "ag2": "PASS"}}][0:1])
        with open(self.rt + "/state/%s/state.json" % S1, "w") as f:
            json.dump({"agent_status": {"ag1": "REWORK", "ag2": "PASS"}}, f)
        r = M.routing(s + ".jsonl")
        self.assertEqual(r["sendmessage"], {"resumed": 2, "queued": 1, "error": 2, "unknown": 1})
        self.assertEqual(r["worker_reuse"], 2)
        self.assertEqual((r["continuation_count"], r["messages_to_active_agents"], r["continuations_ambiguous"], r["new_delegations"]), (2, 1, 0, 1))
        self.assertEqual(r["corrections_evidenced"], 0)  # ag1 is not an implementer/worker here
        self.assertEqual(r["sendmessage_failed"], 2)  # error only; unknown is its own class

    def test_evidenced_once_per_implementer_only(self):
        rows = [use("m%d" % i, "SendMessage", {"to": t}) for i, t in enumerate(("ag1", "ag1", "ag2"))]
        rows = [x for i, m in enumerate(rows) for x in (m, res("m%d" % i, json.dumps({"success": True, "resumedAgentId": ("ag1", "ag1", "ag2")[i]})))]
        s = self.pj + "/proj/" + S1
        w(s + ".jsonl", rows + [res("", "x"), res("", "x")])
        for a, t in (("ag1", "implementer"), ("ag2", "reviewer")):
            w("%s/subagents/agent-%s.jsonl" % (s, a), [{"type": "user"}])
            with open("%s/subagents/agent-%s.meta.json" % (s, a), "w") as f:
                json.dump({"agentType": t}, f)
        os.makedirs(self.rt + "/state/" + S1)
        with open(self.rt + "/state/%s/state.json" % S1, "w") as f:
            json.dump({"agent_status": {"ag1": "REWORK", "ag2": "REWORK"}}, f)
        self.assertEqual(M.routing(s + ".jsonl")["corrections_evidenced"], 1)
        self.assertEqual(sum(1 for e in M.events(s + ".jsonl")[0] if e[0] == "res" and not e[2]), 2)  # falsy ids are not deduped

    def test_mark_requires_existing_session(self):
        with self.assertRaises(SystemExit):
            M.mark("ghost", "success", "")
        self.assertFalse(os.path.exists(self.rt + "/state/ghost"))


class Resolve(Base):
    def proj(self, name):
        p = self.d + "/" + name
        os.makedirs(p)
        return p

    def args(self, **k):
        return type("A", (), dict(session=None, all=0, today=0, week=0, **k))()

    def test_env_wins_after_clear_and_ambiguity_is_unknown(self):
        p = self.proj("proj")
        os.chdir(p)
        self.tr(p, S1)  # pre-/clear transcript, still in the same dir
        self.tr(p, S2)  # current one
        os.environ["CLAUDE_CODE_SESSION_ID"] = S2
        f, info = M.resolve(self.args())
        self.assertEqual((os.path.basename(f[0]), info["source"]), (S2 + ".jsonl", "env"))
        os.environ.pop("CLAUDE_CODE_SESSION_ID")
        f, info = M.resolve(self.args())
        self.assertEqual((f, info["source"]), ([], "unknown"))
        self.assertEqual(sorted(info["candidates"]), [S1, S2])
        rc, out, err = self.cli(M, [])
        self.assertEqual(rc, 1)
        self.assertIn("ambiguous", err)

    def test_single_candidate_and_other_project_never_mixed(self):
        a, b = self.proj("a"), self.proj("b")
        self.tr(a, S1)
        self.tr(b, S2)
        os.utime(self.pj + "/%s/%s.jsonl" % (A.slug(b), S2), (9e9 - 1, 9e9 - 1))  # globally newest, other project
        os.chdir(a)
        f, info = M.resolve(self.args())
        self.assertEqual([os.path.basename(x) for x in f], [S1 + ".jsonl"])
        self.assertEqual(info["source"], "project")

    def test_explicit_validated_and_global_scopes(self):
        p = self.proj("proj")
        os.chdir(p)
        self.tr(p, S1)
        self.tr(p, S2)
        self.assertEqual(M.resolve(self.args(**{}))[0], [])
        a = self.args(); a.session = "nope"
        self.assertEqual(M.resolve(a)[0], [])
        a.session = S2
        self.assertEqual(len(M.resolve(a)[0]), 1)
        a = self.args(); a.all = 1
        self.assertEqual(len(M.resolve(a)[0]), 2)

    def test_worktree_maps_to_main_checkout(self):
        main = self.proj("main")
        sh("git", "init", "-q", main)
        sh("git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "i", cwd=main)
        wt = self.d + "/wt"
        sh("git", "worktree", "add", "-q", wt, cwd=main)
        self.tr(main, S1)  # session started in the main checkout
        os.chdir(wt)
        f, info = M.resolve(self.args())
        self.assertEqual((os.path.basename(f[0]), info["source"]), (S1 + ".jsonl", "project"))
        # doctor: memory used was the main checkout's
        mem = "%s/%s/memory" % (self.pj, A.slug(main))
        os.makedirs(mem)
        open(mem + "/MEMORY.md", "w").write("m")
        self.assertEqual(D.memory_state(wt, None)["state"], "present")
        self.tr(main, S1, [{"type": "user", "message": {"content": [{"type": "tool_use", "input": {"file_path": mem + "/MEMORY.md"}}]}}])
        p, _ = D.session_for(wt)
        self.assertEqual(D.memory_state(wt, p)["state"], "observed_in_use")
        os.remove(mem + "/MEMORY.md")
        self.assertEqual(D.memory_state(wt, None)["state"], "absent")
        os.environ["AAR_PROJECTS"] = self.d + "/missing"
        self.assertEqual(D.memory_state(wt, None)["state"], "unverifiable")

    def test_handoff_refuses_ambiguous_and_accepts_env(self):
        p = self.proj("ws")
        os.chdir(p)
        for s in (S1, S2):
            os.makedirs(self.rt + "/state/" + s)
            with open(self.rt + "/state/%s/state.json" % s, "w") as f:
                json.dump({"ws": p}, f)
        out = self.d + "/o.md"
        rc, _, err = self.cli(H, ["-o", out])
        self.assertEqual(rc, 2)
        self.assertFalse(os.path.exists(out))
        os.environ["CLAUDE_CODE_SESSION_ID"] = S2
        rc, _, err = self.cli(H, ["-o", out])
        self.assertEqual(rc, 0)
        self.assertIn("session=" + S2, err)


class Synthetic(Base):
    def msg(self, i, model, n):
        u = dict.fromkeys(M.KEYS, n)
        return {"type": "assistant", "timestamp": "t", "message": {"id": i, "model": model, "usage": u}}

    def test_synthetic_does_not_null_totals(self):
        s = self.pj + "/proj/" + S1
        w(s + ".jsonl", [self.msg("a", "known", 5), self.msg("b", "<synthetic>", 0)])
        os.makedirs(self.rt, exist_ok=True)
        with open(self.rt + "/config.json", "w") as f:
            json.dump({"prices_usd_per_mtok": {"known": {"in": 1, "out": 1, "cache_read": 1, "cache_write_5m": 1, "cache_write_1h": 1, "source": "t", "date": "d"}}}, f)
        r = M.aggregate([M.analyze(s + ".jsonl")])
        self.assertNotIn("<synthetic>", r["models"])
        self.assertNotIn("price missing", M.fmt(r, "summary"))
        w(s + ".jsonl", [self.msg("a", "known", 5), self.msg("c", "real-unpriced", 3)])  # a real unpriced model still gives N/A
        self.assertIn("price missing", M.fmt(M.aggregate([M.analyze(s + ".jsonl")]), "summary"))


class MainCheckout(Base):
    def test_fallback_without_path_format_flag(self):
        main = self.d + "/main"
        os.makedirs(main)
        sh("git", "init", "-q", main)
        sh("git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "i", cwd=main)
        wt = self.d + "/wt"
        sh("git", "worktree", "add", "-q", wt, cwd=main)
        real = subprocess.run
        def old_git(cmd, *a, **k):  # git < 2.31: the flag is rejected
            if "--path-format=absolute" in cmd:
                return subprocess.CompletedProcess(cmd, 129, "", "usage")
            return real(cmd, *a, **k)
        subprocess.run = old_git
        self.addCleanup(setattr, subprocess, "run", real)
        self.assertEqual(A.main_checkout(wt), main)
        self.assertEqual(A.main_checkout(main), main)  # relative ".git" joined with cwd
        subprocess.run = lambda *a, **k: subprocess.CompletedProcess(a[0], 128, "", "")
        self.assertEqual(A.main_checkout(wt), wt)  # both fail: cwd


class Writers(Base):
    def test_env_unmatched_never_falls_to_candidate_and_writers_refuse_guess(self):
        p = self.d + "/ws"
        os.makedirs(p)
        os.chdir(p)
        os.makedirs(self.rt + "/state/" + S1)
        with open(self.rt + "/state/%s/state.json" % S1, "w") as f:
            json.dump({"ws": p}, f)
        out = self.d + "/o.md"
        os.environ["CLAUDE_CODE_SESSION_ID"] = S3  # well-formed, no state
        rc, _, err = self.cli(H, ["-o", out])
        self.assertEqual(rc, 2)
        self.assertFalse(os.path.exists(out))
        import lifecycle as L
        rc, _, err = self.cli(L, ["snooze"])
        self.assertNotEqual(rc, 0)
        self.assertNotIn("snoozed_until", json.load(open(self.rt + "/state/%s/state.json" % S1)))
        os.environ.pop("CLAUDE_CODE_SESSION_ID")  # no env + one candidate: reads may use it, writers refuse
        self.assertEqual(A.resolve_session(None, lambda x: True, lambda: [S1])["sid"], S1)
        self.assertIsNone(A.resolve_session(None, lambda x: True, lambda: [S1], write=True)["sid"])
        rc, _, _ = self.cli(L, ["snooze"])
        self.assertNotEqual(rc, 0)


class NoData(unittest.TestCase):
    def test_statusline_no_data_is_not_healthy(self):
        out = SL.render('{"session_id":"x1"}')
        self.assertIn("NO DATA", out)
        self.assertNotIn("HEALTHY", out)
        z = '{"session_id":"x1","context_window":{"current_usage":{"input_tokens":0,"cache_read_input_tokens":0}}}'
        self.assertIn("NO DATA", SL.render(z))


if __name__ == "__main__":
    unittest.main()
