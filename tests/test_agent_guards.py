import json, os, subprocess, sys, tempfile, time, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
RUNTIME = os.path.normpath(os.path.join(HERE, "..", "plugin", "runtime"))
HOOK = os.path.join(RUNTIME, "aar_hook.py")
sys.path.insert(0, RUNTIME)
import aarlib as A
import aar_hook as H


class Base(unittest.TestCase):
    def setUp(self):
        self.r = tempfile.mkdtemp()
        self.cfgdir = tempfile.mkdtemp()
        self.sid = "g1"

    def cfg(self, c):
        with open(os.path.join(self.r, "config.json"), "w") as f:
            json.dump(c, f)

    def hook(self, ev, **kw):
        d = {"session_id": self.sid, "cwd": self.cfgdir, "hook_event_name": ev, **kw}
        e = {**os.environ, "AAR_HOME": self.r, "CLAUDE_CONFIG_DIR": self.cfgdir}
        p = subprocess.run([sys.executable, HOOK], input=json.dumps(d), capture_output=True, text=True, env=e)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertLessEqual(len(p.stdout.strip().splitlines()), 1, p.stdout)
        return json.loads(p.stdout)["hookSpecificOutput"] if p.stdout.strip() else None


class GitGuard(Base):
    def start(self, aid, ty="aar:implementer", cwd=None):
        self.hook("SubagentStart", agent_id=aid, agent_type=ty, **({"cwd": cwd} if cwd else {}))

    def git(self, cmd, aid="a1", ty="aar:implementer", cwd=None):
        kw = {"agent_id": aid, "agent_type": ty} if aid else {}
        if cwd:
            kw["cwd"] = cwd
        return self.hook("PreToolUse", tool_name="Bash", tool_input={"command": cmd}, **kw)

    def denied(self, o):
        return bool(o) and o.get("permissionDecision") == "deny"

    RISKY = ("git stash", "git stash push -m x", "git stash pop", "git stash drop", "git reset --hard", "git reset --hard HEAD~1",
             "git checkout -- a.py", "git checkout .", "git checkout HEAD -- a.py", "git restore a.py", "git restore --worktree a.py",
             "git clean -fd", "git clean -f", "git clean -xdf", "git commit -a -m x", "git commit -am x", "git commit --all -m x",
             "git -C /tmp/x stash", "cd x && git stash", "sudo git reset --hard",
             "aar run -- git reset --hard", "aar run --raw -- git stash", "aar run -c 'git stash && pytest'", "aar run -- sudo git clean -fd",
             "aar run --budget 500 -- git stash", "sudo env X=1 git reset --hard", "nohup aar run -- git clean -fd", "aar run -- aar run -- git stash",
             '"git" \'stash\'', "aar run -- sudo -u x git stash", "sudo -u x git stash", "aar run -- bash -c 'git stash'", "aar run -- env -i git stash",
             "timeout 5 git stash", "timeout -s KILL 5 git stash", "timeout -k 5 10 git stash", "timeout --signal=KILL 5 git stash", "nice -n 5 git stash", "aar run -- " * 6 + "git stash")
    SAFE = ("git stash list", "git stash show -p", "git status", "git diff", "git log --oneline", "git checkout -b feat", "git checkout main",
            "git reset --soft HEAD~1", "git reset HEAD a.py", "git restore --staged a.py", "git clean -n", "git clean -fdn", "git commit -m x",
            "git commit -m 'fix a > b'", "git add a.py", "git commit a.py -m x", "git commit -mall", "echo git stash", "git worktree add ../w",
            "cat <<EOF\ngit stash\nEOF", "aar run -- pytest -q", "aar run -- git status", "aar q grep foo", "aar run -- bash -c 'pytest -q'")

    def test_runwrap_script_and_redirect_amp_shapes(self):
        for c in ("python3 /x/plugin/runtime/runwrap.py -- git stash", "python3 /x/runwrap.py --budget 500 -- git stash", "runwrap.py -- git stash"):
            self.assertEqual(H.git_risky(c), "git stash", c)
        self.assertIsNone(H.git_risky("python3 /x/runwrap.py -- pytest -q"))

    def test_audit_round_shapes(self):
        for c, want in ((": & git stash", "git stash"), ("pytest |& git stash", "git stash"), ("ls >&2; git stash", "git stash"),
                        ("python3 /x/plugin/runtime/aar.py run -- git stash", "git stash"), ("python3 /x/bin/aar run -- git stash", "git stash"),
                        ("aar.py run -- git stash", "git stash"), ("aar run -- bash -ce 'git stash'", "git stash"), ("aar run -- sh -ec 'git stash'", "git stash"),
                        ("exec git stash", "git stash"), ("stdbuf -oL git stash", "git stash"), ("stdbuf -o L git stash", "git stash"), ("setsid git stash", "git stash"),
                        ("ionice -c 3 git stash", "git stash"), ("ionice -c3 git stash", "git stash"), ("builtin git stash", "git stash")):
            self.assertEqual(H.git_risky(c), want, c)
        for c in ("aar run -c 'git \"$0\"' stash", "aar run -- bash -c 'git \"$1\"' x stash", "aar run -c 'git $@' stash", "aar run -c 'git ${1}' x stash",
                  "aar run -- bash -ce 'git $*' stash"):
            self.assertEqual(H.git_risky(c), H.NEST, c)
        for c in ("echo a 2>&1 && git status", "git status &>/dev/null", "git stash list 2>&1", "aar run -c 'echo hi' x", "aar run -c 'echo $HOME' x",
                  "python3 /x/bin/aar q grep foo", "python3 x.py run -- git stash"):
            self.assertIsNone(H.git_risky(c), c)

    def test_pure_classification(self):
        for c in self.RISKY:
            self.assertIsNotNone(H.git_risky(c), c)
        for c in self.SAFE:
            self.assertIsNone(H.git_risky(c), c)

    def test_concurrent_owner_denies(self):
        self.start("a1"); self.start("a2", "aar:worker")
        for c in ("git stash", "git reset --hard", "git checkout -- x", "git checkout .", "git restore x", "git clean -fd", "git commit -am x"):
            o = self.git(c)
            self.assertTrue(self.denied(o), c)
            self.assertIn("another owner is working in this worktree", o["permissionDecisionReason"])
            self.assertIn("commit only your own paths", o["permissionDecisionReason"])

    def test_different_worktrees_allow_same_deny(self):
        a, b = os.path.join(self.r, "wa"), os.path.join(self.r, "wb")
        os.makedirs(a); os.makedirs(b)
        self.start("a1", cwd=a); self.start("a2", cwd=b)
        self.assertIsNone(self.git("git stash", cwd=a))
        self.start("a3", cwd=a)
        self.assertTrue(self.denied(self.git("git stash", cwd=a)))
        self.assertTrue(self.denied(self.git("git stash", cwd=os.path.join(a, "sub"))))  # subdir of the same worktree

    def test_target_dash_C_and_cd(self):
        m, w = os.path.join(self.r, "m"), os.path.join(self.r, "w")
        os.makedirs(m); os.makedirs(w)
        self.start("a1", cwd=m); self.start("a2", cwd=m)
        self.assertTrue(self.denied(self.git("git stash", cwd=m)))
        self.assertIsNone(self.git("git -C ../w stash", cwd=m))
        self.assertIsNone(self.git("cd ../w && git stash", cwd=m))
        self.assertTrue(self.denied(self.git("git -C ../m stash", cwd=w)))
        self.assertEqual(H.git_target("git -C ../w stash", m), w)
        self.assertEqual(H.git_target("cd ../w && git stash", m), w)
        self.assertEqual(H.git_target("git stash", m), m)
        self.assertTrue(self.denied(self.git("aar run -- git -C ../m stash", cwd=w)))
        self.assertTrue(self.denied(self.git("aar run -c 'cd ../m && git reset --hard'", cwd=w)))
        self.assertIsNone(self.git("aar run -- git -C ../w stash", cwd=m))
        self.assertEqual(H.git_target("aar run -c 'cd ../w && git stash'", m), w)
        self.assertEqual(H.git_target("aar run -- sudo -u x git -C ../w stash", m), w)

    def test_old_record_without_cwd_counts_as_same(self):
        self.start("a1"); self.start("a2")
        p = os.path.join(self.r, "state", self.sid, "state.json")
        st = json.load(open(p))
        st["active"]["a2"] = st["active"]["a2"][:2]
        json.dump(st, open(p, "w"))
        self.assertTrue(self.denied(self.git("git stash", cwd=os.path.join(self.r, "elsewhere"))))

    def test_safe_commands_allowed_with_concurrent_owner(self):
        self.start("a1"); self.start("a2")
        for c in ("git stash list", "git status", "git diff", "git log -3", "git add f", "git commit -m x", "git restore --staged f"):
            self.assertIsNone(self.git(c), c)

    def test_single_agent_allowed(self):
        self.start("a1")
        self.assertIsNone(self.git("git stash"))
        self.assertIsNone(self.git("git commit -am x"))

    def test_scout_is_not_an_owner(self):
        self.start("a1"); self.start("s1", "aar:scout")
        self.assertIsNone(self.git("git stash"))

    def test_main_thread_allowed(self):
        self.start("a1"); self.start("a2")
        self.assertIsNone(self.git("git stash", aid=None))

    def test_stopped_agent_does_not_count(self):
        self.start("a1"); self.start("a2")
        self.hook("SubagentStop", agent_id="a2", agent_type="aar:implementer", last_assistant_message="status: PASS")
        self.assertIsNone(self.git("git stash"))

    def test_stale_agent_does_not_count(self):
        self.start("a1"); self.start("a2")
        p = os.path.join(self.r, "state", self.sid, "state.json")
        st = json.load(open(p))
        st["active"]["a2"][1] = time.time() - 4000
        json.dump(st, open(p, "w"))
        self.assertIsNone(self.git("git stash"))

    def test_other_agent_hook_marks_active_without_start(self):  # a resumed agent has no SubagentStart
        self.hook("PostToolUse", tool_name="Read", tool_input={"file_path": "/x"}, tool_response="x", agent_id="a2", agent_type="aar:implementer")
        self.start("a1")
        self.assertTrue(self.denied(self.git("git stash")))

    def test_agent_prompts_carry_rule(self):
        for n in ("implementer", "worker"):
            t = open(os.path.join(RUNTIME, "..", "agents", n + ".md")).read()
            self.assertIn("In a shared worktree never run git stash/reset/checkout/clean/restore or commit -a; stage only your own paths.", t)


class ColdAdvisory(Base):
    def setUp(self):
        super().setUp()
        self.tp = os.path.join(tempfile.mkdtemp(), "S.jsonl")
        open(self.tp, "w").close()
        os.makedirs(os.path.join(self.tp[:-6], "subagents"))

    def agent(self, aid="ag1", ctx=50000, idle=400, req=None, ephemeral_1h=0):
        p = os.path.join(self.tp[:-6], "subagents", f"agent-{aid}.jsonl")
        u = {"input_tokens": 1, "cache_read_input_tokens": ctx, "cache_creation_input_tokens": 0,
             "cache_creation": {"ephemeral_1h_input_tokens": ephemeral_1h, "ephemeral_5m_input_tokens": 0}}
        with open(p, "w") as f:
            f.write(json.dumps({"type": "assistant", **({"promptCacheRequested": req} if req else {}), "message": {"usage": u}}) + "\n")
        os.utime(p, (time.time() - idle, time.time() - idle))

    def send(self, to="ag1"):
        return self.hook("PreToolUse", tool_name="SendMessage", tool_input={"to": to, "message": "x"}, transcript_path=self.tp)

    def ctx(self, o):
        return (o or {}).get("additionalContext", "")

    def test_idle_beyond_ttl_advises(self):
        self.agent(idle=400)
        c = self.ctx(self.send())
        self.assertIn("cache for this agent has likely expired (6 min idle > TTL 5 min)", c)
        self.assertIn("re-writes ~50001 tokens [ESTIMATE]", c)
        self.assertIn("fresh agent with a compact brief may cost less", c)

    def test_no_advice_within_ttl_or_small_context(self):
        self.agent(idle=100)
        self.assertNotIn("expired", self.ctx(self.send()))
        self.agent(idle=400, ctx=20000)
        self.assertNotIn("expired", self.ctx(self.send()))
        self.agent(idle=400, ctx=30000)
        self.assertIn("expired", self.ctx(self.send()))  # boundary: >= 30000

    def test_one_hour_ttl(self):
        self.agent(idle=400, req="1h")
        self.assertNotIn("expired", self.ctx(self.send()))
        self.agent(idle=3700, req="1h")
        self.assertIn("TTL 60 min", self.ctx(self.send()))
        self.agent(idle=400, ephemeral_1h=5)
        self.assertNotIn("expired", self.ctx(self.send()))

    def test_config_off(self):
        self.cfg({"reuse": {"cold_advisory": False}})
        self.agent(idle=400)
        self.assertNotIn("expired", self.ctx(self.send()))

    def test_combines_with_big_context_advisory_in_one_json(self):
        self.agent(idle=400, ctx=130000)
        c = self.ctx(self.send())
        self.assertIn("expired", c)
        self.assertIn("reusing this agent is risky", c)

    def test_config_validation(self):
        self.assertTrue(A.validate({"reuse": {"cold_advisory": "yes"}}))
        self.assertEqual(A.validate({"reuse": {"cold_advisory": False}}), [])


class Profiles(Base):
    def policy(self):
        with open(os.path.join(RUNTIME, "policy.md"), encoding="utf-8") as f:
            return f.read().replace("{{DETAIL}}", os.path.join(RUNTIME, "policy-detail.md"))

    def start(self):
        return self.hook("SessionStart", source="startup")["additionalContext"]

    def test_balanced_identical(self):
        self.assertEqual(self.start(), self.policy())
        self.r = tempfile.mkdtemp(); self.cfg({"profile": "balanced"})
        self.assertEqual(self.start(), self.policy())

    def test_economy_and_precision_render(self):
        base = self.policy().splitlines()
        for prof, must in (("economy", ("implementer Sonnet low (medium for bugfix/refactor)", "auditor Opus medium", "worker Haiku low")),
                           ("precision", ("researcher Sonnet medium", "implementer Sonnet high", "scout Haiku medium"))):
            self.r = tempfile.mkdtemp(); self.cfg({"profile": prof})
            got = self.start().splitlines()
            self.assertEqual(len(got), len(base))
            diff = [(a, b) for a, b in zip(base, got) if a != b]
            self.assertEqual(len(diff), 1, prof)
            line = diff[0][1]
            self.assertTrue(line.startswith("Models ("), line)
            self.assertIn("pass `model` and `effort` explicitly in the Agent call", line)
            self.assertIn(f"profile {prof}", line)
            self.assertIn("Escalate on evidence, max 2 distinct retries; raise implementer effort above its default", line)  # default-relative tail survives every profile
            for m in must:
                self.assertIn(m, line)

    def test_invalid_rejected(self):
        self.assertTrue(A.validate({"profile": "turbo"}))
        self.assertTrue(A.validate({"profile": 1}))
        self.assertEqual(A.validate({"profile": "economy"}), [])
        self.cfg({"profile": "turbo"})
        self.assertEqual(self.start(), self.policy())
        self.assertEqual(A.load_json(os.path.join(RUNTIME, "defaults.json"), {})["profile"], "balanced")

    def test_render_models_pure(self):
        t = self.policy()
        self.assertEqual(H.render_models(t, "balanced"), t)
        self.assertEqual(H.render_models(t, "nope"), t)
        self.assertNotEqual(H.render_models(t, "economy"), t)


class Canary(unittest.TestCase):
    def status(self, text, ty="aar:worker"):
        st, cn = {}, {"checks": {}}
        H.handoff(st, cn, ty, text)
        return cn["checks"]["handoff"]["status"], st.get("handoff_fails", 0)

    def test_decorated_status_lines_pass(self):
        for t in ("**status: PASS**\nsummary: x", "status: **PASS**", "- status: BLOCKED", "STATUS: pass", "* **Status**: PARTIAL",
                  "> status: REWORK", "# status: PASS", "`status: PASS`", "Status:   Pass", "status: PASS", "intro\n  status: PASS"):
            self.assertEqual(self.status(t)[0], "PASS", t)
        st, cn = {}, {"checks": {}}
        H.handoff(st, cn, "aar:worker", "**status: pass**", "w1")
        self.assertEqual(st["agent_status"]["w1"], "PASS")

    def test_status_after_first_15_lines_decorated_fails(self):
        late = "\n".join(["x"] * 15) + "\n**status: PASS**"
        self.assertEqual(self.status(late), ("FAIL", 1))
        self.assertEqual(self.status("\n".join(["x"] * 14) + "\n**status: PASS**")[0], "PASS")
        self.assertEqual(self.status("\n".join(["x"] * 30) + "\nstatus: PASS")[0], "PASS")  # bare form keeps working anywhere

    def test_garbage_still_fails(self):
        for t in ("", "all done", "status: DONE", "**status: DONE**", "my status: PASS is great", "statusX: PASS",
                  "Alex: all done", "Alex: my status PASS", "Alex: status: DONE", "Alex status: DONE", "statusPASS"):
            self.assertEqual(self.status(t)[0], "FAIL", t)

    def test_salutation_prefix(self):
        for t, want in (("SubagentHandback\n\nAlex: status PARTIAL. Most repos", "PARTIAL"), ("Alex, status: PASS", "PASS"),
                        ("Alex \u2014 status: PASS", "PASS"), ("Alex \u2013 status BLOCKED", "BLOCKED"), ("Alex - status: REWORK", "REWORK"),
                        ("**Alex**: status: BLOCKED", "BLOCKED"), ("> **Alex:** status PASS", "PASS")):
            st, cn = {}, {"checks": {}}
            H.handoff(st, cn, "aar:worker", t, "w1")
            self.assertEqual((cn["checks"]["handoff"]["status"], st["agent_status"]["w1"]), ("PASS", want), t)
        late = "\n".join(["x"] * 15) + "\nAlex: status PASS"  # same 15-line window as the decorated form
        self.assertEqual(self.status(late)[0], "FAIL")
        self.assertEqual(self.status("status PASS")[0], "FAIL")  # colon-less only behind a salutation

    def test_verdict_reports(self):
        for t, want in (("VERDICT: PASS\nfindings", "PASS"), ("**VERDICT:** NO BLOCKER\nx", "PASS"), ("Verdict: FAIL", "REWORK"),
                        ("## Verdict: NO BLOCKERS", "PASS"), ("> **Verdict**: PASS with caveats", "PASS"), ("verdict: blocked", "BLOCKED"),
                        ("VERDICT: PARTIAL", "PARTIAL"), ("Alex, VERDICT: PASS", "PASS"), ("VERDICT: REWORK", "REWORK")):
            st, cn = {}, {"checks": {}}
            H.handoff(st, cn, "aar:reviewer", t, "w1")
            self.assertEqual((cn["checks"]["handoff"]["status"], st["agent_status"]["w1"]), ("PASS", want), t)

    def test_verdict_followed_by_a_pass_word_on_the_next_line(self):
        for t, want in (("VERDICT: PASS\nPassed: 14/14 tests", "PASS"), ("VERDICT: FAIL\nPass 1 ok", "REWORK")):
            st, cn = {}, {"checks": {}}
            H.handoff(st, cn, "aar:reviewer", t, "w1")
            self.assertEqual((cn["checks"]["handoff"]["status"], st["agent_status"]["w1"]), ("PASS", want), t)

    def test_verdict_unprovable_or_late_is_not_pass(self):
        for t in ("VERDICT: maybe", "VERDICT:", "my verdict: PASS", "The verdict is PASS", "VERDICT PASS", "no verdict: PASS"):
            self.assertEqual(self.status(t)[0], "FAIL", t)
        self.assertEqual(self.status("\n".join(["x"] * 15) + "\nVERDICT: PASS")[0], "FAIL")
        self.assertEqual(self.status("VERDICT: NOT PASS")[0], "FAIL")


if __name__ == "__main__":
    unittest.main()
