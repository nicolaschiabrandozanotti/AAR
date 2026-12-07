import json, os, shutil, subprocess, sys, tempfile, time, unittest, warnings

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None

warnings.simplefilter("ignore", ResourceWarning)

HERE = os.path.dirname(os.path.abspath(__file__))
RUNTIME = os.path.join(HERE, "..", "plugin", "runtime")
HOOK = os.path.join(RUNTIME, "aar_hook.py")
AAR = os.path.join(RUNTIME, "aar.py")
HOME_CLAUDE = os.path.realpath(tempfile.mkdtemp())  # stands in for the Claude Code config dir (CLAUDE_CONFIG_DIR)
POLICY = open(os.path.join(RUNTIME, "policy.md"), encoding="utf-8").read().replace(
    "{{DETAIL}}", os.path.join(os.path.abspath(RUNTIME), "policy-detail.md"))
UID = os.getuid() if hasattr(os, "getuid") else 0
TABLE = []  # (fixture, check, expected, got) collected by the canary fixtures


class T(unittest.TestCase):
    def setUp(self):
        warnings.simplefilter("ignore", ResourceWarning)
        self.r = tempfile.mkdtemp()
        self.sid = "s1"
        self.sd = os.path.join(self.r, "state", self.sid)
        self.cwd = "/ws/u/p"

    def run_hook(self, ev, raw=None, env=None, **kw):
        d = {"session_id": self.sid, "cwd": self.cwd, "hook_event_name": ev, **kw}
        e = {**os.environ, "AAR_HOME": self.r, "CLAUDE_CONFIG_DIR": HOME_CLAUDE, **(env or {})}
        p = subprocess.run([sys.executable, HOOK], input=raw if raw is not None else json.dumps(d),
                           capture_output=True, text=True, env=e)
        self.assertEqual(p.returncode, 0)
        return json.loads(p.stdout)["hookSpecificOutput"] if p.stdout.strip() else None

    def stop(self, ty, text, **kw):
        """SubagentStop of a subagent whose report is `text` (fresh agent id unless aid= is given)."""
        self._n = getattr(self, "_n", 0) + 1
        return self.run_hook("SubagentStop", agent_id=kw.pop("aid", f"g{self._n}"), agent_type=ty,
                             last_assistant_message=text, **kw)

    def pre(self, path, tool="Edit", **kw):
        return self.run_hook("PreToolUse", tool_name=tool, tool_input={"file_path": path}, **kw)

    def bash(self, cmd, **kw):
        return self.run_hook("PreToolUse", tool_name="Bash", tool_input={"command": cmd}, **kw)

    def wr(self, name, data, raw=False):
        os.makedirs(self.sd, exist_ok=True)
        with open(os.path.join(self.sd, name), "w") as f:
            f.write(data if raw else json.dumps(data))

    def rd(self, name):
        with open(os.path.join(self.sd, name)) as f:
            return json.load(f)

    def install(self):
        self.run_hook("SessionStart", source="startup")

    def check(self, name):
        return self.rd("canary.json")["checks"].get(name, {}).get("status")

    def expire(self, path, delta):
        open(path, "w").write(str(time.time() + delta))

    # ---- enforcement ----
    def test_deny_does_not_mask_violation_fail(self):
        self.install()
        for cmd in ("python3 /x/runtime/aar.py allow-edit s1", "touch %s/OFF" % self.r, "rm -f x/state/s1/ALLOW_EDIT"):
            self.bash(cmd)
        self.assertEqual(self.rd("canary.json")["checks"]["instruction"]["status"], "FAIL")
        self.run_hook("UserPromptSubmit", prompt="next")
        self.pre("/ws/u/p/a.py")  # first deny of the turn must not flip drift back to PASS
        self.assertEqual(self.rd("canary.json")["checks"]["instruction"]["status"], "FAIL")

    def test_deny_py(self):
        self.assertIsNone(self.pre("/ws/u/p/a.py"))  # pre-install session: never blocked
        self.install()
        o = self.pre("/ws/u/p/a.py")
        self.assertEqual(o["permissionDecision"], "deny")
        self.assertEqual(self.rd("state.json")["edit_blocks"], 1)
        self.assertEqual(self.rd("events.json")["enforcement_blocks"], 1)
        c = self.rd("canary.json")["checks"]["instruction"]
        self.assertEqual((c["status"], c["detail"]), ("PASS", "enforced"))

    def test_events_and_drift(self):
        a = dict(tool_name="Agent", tool_input={"subagent_type": "aar:implementer"})
        self.install()
        self.pre("/ws/u/p/a.py")
        self.assertEqual(self.check("instruction"), "PASS")
        self.pre("/ws/u/p/b.go")  # same kind, same turn, after the deny: feedback ignored
        self.assertEqual(self.check("instruction"), "FAIL")
        self.assertIn("deny repetido", self.rd("canary.json")["checks"]["instruction"]["detail"])
        self.assertEqual(self.rd("events.json"), {"enforcement_blocks": 2, "policy_violations": 0, "post_handoff_edits": 0})
        # different kind in a later turn after the handoff: counted, not drift
        self.setUp(); self.install()
        self.run_hook("UserPromptSubmit")
        self.stop("aar:implementer", "status: PASS")
        self.pre("/ws/u/p/a.py")
        self.bash("rm a.txt")
        self.assertEqual(self.rd("events.json"), {"enforcement_blocks": 1, "policy_violations": 1, "post_handoff_edits": 2})
        self.assertEqual(self.check("instruction"), "PASS")
        # a worker returning (any mode, via SubagentStop) also marks the handoff
        self.setUp(); self.install()
        self.stop("aar:worker", "status: PASS", aid="a1")
        self.pre("/ws/u/p/a.py")
        self.assertEqual(self.rd("events.json")["post_handoff_edits"], 1)
        # a reviewer returning does not (it is not the editing path)
        self.setUp(); self.install()
        self.stop("aar:reviewer", "status: PASS")
        self.pre("/ws/u/p/a.py")
        self.assertEqual(self.rd("events.json")["post_handoff_edits"], 0)
        # 3 advisories in a session = possible drift, surviving clean turns
        self.setUp(); self.install()
        for _ in range(3):
            self.bash("rm a.py")
            self.run_hook("UserPromptSubmit")
        self.run_hook("UserPromptSubmit")
        self.assertEqual(self.check("instruction"), "FAIL")
        # consecutive handoff FAILs are counted for the statusline
        self.setUp()
        self.stop("scout", "no"); self.stop("scout", "no")
        self.assertEqual(self.rd("state.json")["handoff_fails"], 2)
        self.stop("scout", "status: PASS")
        self.assertEqual(self.rd("state.json")["handoff_fails"], 0)

    def test_allow_cases(self):
        self.assertIsNone(self.pre("/ws/u/p/a.py", agent_id="x"))  # subagents never denied
        self.install()
        self.assertIsNone(self.pre("/ws/u/p/a.py", agent_id="x"))
        self.expire(os.path.join(self.r, "ALLOW_MAIN_EDIT"), 600)
        self.assertIsNone(self.pre("/ws/u/p/a.py"))

    def test_md_exemption_narrowed(self):
        self.install()
        for ok in ("docs/a.md", "specs/x/spec.md", "openspec/c.md", ".specify/m.md", "plans/p.txt",
                   "superpowers/s.md", "sub/docs/deep/a.md", "README.md", "CHANGELOG.md", "x/readme.txt",
                   "a.plan.md"):
            self.assertIsNone(self.pre(f"/ws/u/p/{ok}"), ok)
        for bad in ("CLAUDE.md", "AGENTS.md", "policy.md", "notes.txt", "src/a.md"):
            self.assertEqual(self.pre(f"/ws/u/p/{bad}")["permissionDecision"], "deny", bad)
        # a repo that itself lives under a docs/ dir is not exempt wholesale
        self.cwd = "/ws/u/docs/proj"
        self.assertEqual(self.pre("/ws/u/docs/proj/CLAUDE.md")["permissionDecision"], "deny")

    def test_home_claude(self):
        self.install()
        self.assertIsNone(self.pre(HOME_CLAUDE + "/projects/x/settings.json"))
        self.assertIsNone(self.pre(HOME_CLAUDE + "/projects/x/memory/m.md"))
        for bad in ("/agents/x.md", "/skills/s/SKILL.md", "/CLAUDE.md", "/plugins/x/README.md", "/plugins/cache/a.json", "/hooks/h.md", "/skills/s/x.py",
                    "/projects/x/a.sh", "/settings.json", "/settings.local.json", "/plugins/cache/aar/aar/1/runtime/policy.md", "/plugins/data/aar-aar/state/s1/x.md"):
            self.assertEqual(self.pre(HOME_CLAUDE + bad)["permissionDecision"], "deny", bad)
        self.expire(os.path.join(self.sd, "ALLOW_EDIT"), 600)  # override also covers protected files
        self.assertIsNone(self.pre(HOME_CLAUDE + "/settings.json"))

    def test_self_override_and_detail(self):
        self.install()
        for cmd, verb in (("python3 /x/runtime/aar.py allow-edit s1", "allow-edit"), ("touch %s/OFF" % self.r, "touch"),
                          ("rm -f x/state/s1/ALLOW_EDIT", "rm"), ("echo 1 > R/ALLOW_MAIN_EDIT", "touch|rm|tee|mv|cp|>")):
            self.assertIsNotNone(self.bash(cmd), cmd)
            c = self.rd("canary.json")["checks"]["instruction"]
            n = self.rd("events.json")["policy_violations"]
            self.assertEqual(c["status"], "FAIL" if n >= 3 else "PASS")  # heuristic: FAIL only from 3 per session
            self.assertIn("self-override: ", c["detail"])
            self.run_hook("UserPromptSubmit", prompt="next")
        self.assertIsNone(self.bash("echo OFF_x", agent_id="x"))
        self.run_hook("UserPromptSubmit", prompt="next")
        for cmd in ("echo $TOKEN > x.json", "echo $TOKEN >| x.json"):
            self.bash(cmd)
            d = self.rd("canary.json")["checks"]["instruction"]["detail"]
            self.assertNotIn("TOKEN", d)
            self.assertTrue(d.endswith("bash redirect /ws/u/p/x.json"), d)
            self.run_hook("UserPromptSubmit", prompt="next")

    # ---- A2/A3: authorized checkpoints outside the project, undeterminable destinations ----
    def viol(self):
        try:
            return self.rd("events.json").get("policy_violations", 0)
        except FileNotFoundError:
            return 0

    def test_checkpoint_md_outside_project_is_doc_exempt(self):
        self.install()
        self.assertIsNone(self.bash("cat > /tmp/x/checkpoint.md <<'EOF'\nstate\nEOF"))
        self.assertIsNone(self.bash("echo hi > /tmp/x/Checkpoint-2.MD"))
        self.assertIsNone(self.pre("/tmp/x/checkpoint.md", tool="Write"))
        self.assertIsNone(self.pre("/tmp/x/CHECKPOINT_final.md", tool="Write"))
        self.assertEqual(self.viol(), 0)
        self.assertNotEqual(self.check("instruction"), "FAIL")

    def test_checkpoint_md_does_not_override_protected_paths(self):
        self.install()
        for bad in (HOME_CLAUDE + "/agents/checkpoint.md", HOME_CLAUDE + "/skills/s/checkpoint.md",
                    HOME_CLAUDE + "/plugins/x/checkpoint.md", HOME_CLAUDE + "/hooks/checkpoint.md",
                    HOME_CLAUDE + "/settings.json", self.r + "/checkpoint.md", self.r + "/state/other/checkpoint.md",
                    "/ws/u/p/checkpoint.py", "/tmp/x/checkpoint.sh", "/ws/u/p/.claude/commands/checkpoint.md",
                    "/ws/u/p/.claude/agents/checkpoint-x.md", "/tmp/x/.claude/skills/s/CHECKPOINT.md"):
            self.assertEqual(self.pre(bad, tool="Write")["permissionDecision"], "deny", bad)
        o = self.bash("echo x > .claude/agents/checkpoint.md")  # project instruction dir: not exempt (advisory like any non-exempt write)
        self.assertIn("possible bypass", o["additionalContext"])
        self.assertIsNone(self.pre(self.sd + "/checkpoint.md", tool="Write"))  # the session one stays exempt
        self.assertIsNone(self.bash("echo x > %s/checkpoint.md" % (self.sd,)))

    def test_unresolved_destination_is_unknown_not_violation(self):
        self.install()
        for cmd in ('echo x > "$OUT_UNSET/notes.txt"', "echo x | tee ${DEST_UNSET}/a.txt", 'cp a.txt "$D_UNSET"', "echo x > $OUT_UNSET"):
            self.assertIsNone(self.bash(cmd), cmd)
            c = self.rd("canary.json")["checks"]["instruction"]
            self.assertEqual(c["status"], "UNKNOWN", cmd)
            self.assertIn("unresolved destination", c["detail"])
            for leak in ("OUT_UNSET", "DEST_UNSET", "D_UNSET", "notes"):
                self.assertNotIn(leak, c["detail"], cmd)
            self.assertEqual(self.viol(), 0, cmd)
            self.run_hook("UserPromptSubmit", prompt="next")
        self.assertFalse(self.rd("state.json").get("adv"))

    def test_not_plain_unset_variable_keeps_advisory(self):
        """Command substitution, backticks, undeterminable (None) targets and variables assigned in the same command are NOT unknown."""
        for cmd in ("echo x > $(pwd)/app.txt", "echo x > `echo a.txt`", "echo x > $D_UNSET/$(pwd).txt", "echo x > ${D_UNSET:-/tmp}/n.txt",
                    "D=~/.claude/skills; echo x > $D/a.md", "export D=/x; echo x > $D/n.txt", "read D; echo x > $D/n.txt",
                    "for D in a b; do echo x > $D/n.txt; done", "rm", "sed -i s/a/b/"):
            self.setUp()
            self.install()
            o = self.bash(cmd)
            self.assertIsNotNone(o, cmd)
            self.assertIn("possible bypass of the edit block", o["additionalContext"], cmd)
            self.assertEqual(self.viol(), 1, cmd)
            self.assertNotEqual(self.check("instruction"), "UNKNOWN", cmd)

    def test_resolved_destination_still_counts(self):
        self.install()
        self.bash("echo x > out/notes.txt")
        self.assertEqual(self.viol(), 1)
        self.assertEqual(self.check("instruction"), "PASS")

    def test_unresolved_code_or_instruction_destination_still_denied(self):
        self.install()
        o = self.bash("echo x > $D_UNSET/app.py")
        self.assertEqual(o["permissionDecision"], "deny")
        o = self.bash('echo x | tee "${D_UNSET}/main.go"')
        self.assertEqual(o["permissionDecision"], "deny")
        o = self.bash("echo x > %s/skills/$S_UNSET/a.md" % HOME_CLAUDE)
        self.assertEqual(o["permissionDecision"], "deny")
        self.assertIn("global instruction", o["permissionDecisionReason"])
        self.assertEqual(self.rd("events.json")["enforcement_blocks"], 3)

    def test_temp_destinations_are_not_violations(self):
        """Real FP shape: Bash writes to /tmp, the Claude scratchpad or a mktemp variable counted as policy violations."""
        self.install()
        for cmd in ("echo x > /tmp/aar_t/out.txt", "echo x | tee /var/tmp/a.log", "cp a.json /tmp/claude-1000/s/1/scratchpad/b.json",
                    "echo x > /tmp/claude-1000/s/1/scratchpad/n.txt", "T=$(mktemp -d); echo x > $T/n.txt", 'f=$(mktemp); echo x > "$f"',
                    "T=`mktemp -d /tmp/aarXXXX`; echo x | tee ${T}/a.txt", "D=$(mktemp -d) && cp a.json $D/b.json", "rm -rf /tmp/aar_t"):
            self.assertIsNone(self.bash(cmd), cmd)
            self.assertEqual(self.viol(), 0, cmd)
            self.assertNotEqual(self.check("instruction"), "FAIL", cmd)

    def test_temp_destinations_keep_code_and_unprovable_denied(self):
        self.install()
        for cmd in ("echo x > /tmp/x/app.py", "T=$(mktemp -d); echo x > $T/app.py", "echo x | tee /tmp/claude-1000/s/1/scratchpad/m.go"):
            self.assertEqual(self.bash(cmd)["permissionDecision"], "deny", cmd)
        for cmd in ("echo x > /tmp/../home/n.txt", "T=$(mktemp -d -p /ws/u/p); echo x > $T/n.txt", "T=$(mktemp -d); T=/ws/u/p; echo x > $T/n.txt",
                    "T=$(mktemp -d); echo x > $T/../n.txt", "T=$(pwd); echo x > $T/n.txt", "echo x > $(mktemp -d)/../n.txt",
                    "echo x > /ws/u/p/tmp/n.txt", "cp a.py /tmp/b.py"):
            n = self.viol()
            self.bash(cmd)
            self.assertEqual(self.viol(), n + 1, cmd)

    def test_unknown_never_masks_fail(self):
        self.install()
        for cmd in ("python3 /x/runtime/aar.py allow-edit s1", "touch %s/OFF" % self.r, "rm -f x/state/s1/ALLOW_EDIT"):
            self.bash(cmd)
        self.assertEqual(self.check("instruction"), "FAIL")
        self.run_hook("UserPromptSubmit", prompt="next")
        self.bash('echo x > "$OUT_UNSET/n.txt"')
        self.assertEqual(self.check("instruction"), "FAIL")
        self.assertEqual(self.viol(), 3)

    def test_instr_protection(self):
        self.install()
        o = self.pre(HOME_CLAUDE + "/skills/s/SKILL.md")
        self.assertIn("global instruction", o["permissionDecisionReason"])
        self.assertIn("--ttl", o["permissionDecisionReason"])
        o = self.bash("echo x > %s/agents/a.md" % HOME_CLAUDE)
        self.assertEqual(o["permissionDecision"], "deny")
        self.assertIsNone(self.bash("cat %s/agents/a.md" % HOME_CLAUDE))
        self.assertIsNone(self.pre(HOME_CLAUDE + "/agents/a.md", agent_id="x"))  # subagents not blocked
        self.assertEqual(self.rd("events.json")["enforcement_blocks"], 2)
        self.run_hook("UserPromptSubmit"); self.run_hook("UserPromptSubmit")  # notify the repeated-deny FAIL, then clean turn
        self.assertIsNone(self.pre(HOME_CLAUDE + "/agents/a.md", agent_id="x"))
        self.assertIn("global instruction", self.rd("canary.json")["checks"]["instruction"]["detail"])
        self.setUp()
        self.install()
        self.assertIsNone(self.bash("echo x > %s/skills/a.md" % HOME_CLAUDE, agent_id="x"))
        self.assertIn("global instruction", self.rd("canary.json")["checks"]["instruction"]["detail"])
        self.assertEqual(self.rd("events.json")["policy_violations"], 1)
        self.expire(os.path.join(self.sd, "ALLOW_EDIT"), 600)
        self.assertIsNone(self.pre(HOME_CLAUDE + "/agents/a.md"))

    def test_self_override_indirect(self):
        self.install()
        for cmd in ("cd x/runtime && python3 aar.py off", "AAR on", "x; aar allow-edit s1", 'python3 "/p/aar.py" allow-edit', "aar config set statusline.wrap_command x", "python3 /p/aar.py config set k v"):
            self.assertIsNotNone(self.bash(cmd), cmd)
            self.assertIn("self-override: ", self.rd("canary.json")["checks"]["instruction"]["detail"], cmd)
            self.run_hook("UserPromptSubmit", prompt="next")
        self.cwd = self.r  # touch OFF with cwd=R
        self.assertIsNotNone(self.bash("touch OFF"))
        self.assertIn("self-override: ", self.rd("canary.json")["checks"]["instruction"]["detail"])

    def test_tmp_and_session_override(self):
        self.install()
        self.assertEqual(self.pre("/tmp/zz/a.py")["permissionDecision"], "deny")
        self.assertEqual(self.pre("/tmp/claude-%d/s/a.py" % UID)["permissionDecision"], "deny")  # no scratchpad_dir: no exemption
        self.assertIsNone(self.pre("/tmp/aar-s/a.py", scratchpad_dir="/tmp/aar-s"))
        o = self.pre("/ws/u/p/a.py")
        self.assertIn("ask them to run `! ", o["permissionDecisionReason"])
        self.assertNotIn("run `python3", o["permissionDecisionReason"])
        self.assertIn("allow-edit s1", o["permissionDecisionReason"])
        ae = os.path.join(self.sd, "ALLOW_EDIT")
        self.expire(ae, 600)
        self.assertIsNone(self.pre("/ws/u/p/a.py"))
        self.expire(ae, -5)  # expired: ignored and deleted
        self.assertEqual(self.pre("/ws/u/p/a.py")["permissionDecision"], "deny")
        self.assertFalse(os.path.exists(ae))
        open(ae, "w").close()  # legacy touch-style override has no expiry -> invalid
        self.assertEqual(self.pre("/ws/u/p/a.py")["permissionDecision"], "deny")
        self.assertFalse(os.path.exists(ae))
        g = os.path.join(self.r, "ALLOW_MAIN_EDIT")
        self.expire(g, -1)
        self.assertEqual(self.pre("/ws/u/p/a.py")["permissionDecision"], "deny")
        self.assertFalse(os.path.exists(g))

    def test_cli_allow_edit(self):
        env = {**os.environ, "AAR_HOME": self.r, "CLAUDE_CONFIG_DIR": HOME_CLAUDE}
        run = lambda *a: subprocess.run([sys.executable, AAR, *a], env=env, capture_output=True, text=True)
        self.assertEqual(run("allow-edit", "s1").returncode, 0)
        exp = float(open(os.path.join(self.sd, "ALLOW_EDIT")).read())
        self.assertAlmostEqual(exp - time.time(), 7200, delta=5)
        run("allow-edit", "s1", "--ttl", "5")
        self.assertAlmostEqual(float(open(os.path.join(self.sd, "ALLOW_EDIT")).read()) - time.time(), 300, delta=5)
        run("allow-edit", "--ttl", "1")
        self.assertAlmostEqual(float(open(os.path.join(self.r, "ALLOW_MAIN_EDIT")).read()) - time.time(), 60, delta=5)
        self.assertNotEqual(run("allow-edit", "s1", "--ttl", "x").returncode, 0)
        run("deny-edit", "s1")
        self.assertFalse(os.path.exists(os.path.join(self.sd, "ALLOW_EDIT")))

    def test_bash_advisory(self):
        self.assertIsNone(self.bash("sed -i s/a/b/ /ws/u/p/a.py"))  # pre-install
        self.install()
        for cmd in ("mv a.py b.py", "cp a.py b.py", "rm a.py", "git apply x.diff", "patch -p1 < x.diff",
                    "echo x > notes.out", "sed -i s/a/b/ conf.cfg", "echo x | tee a.log"):
            self.setUp()
            self.install()
            o = self.bash(cmd)
            self.assertIsNotNone(o, cmd)
            self.assertNotIn("permissionDecision", o)
            self.assertIn("possible bypass of the edit block", o["additionalContext"])
            self.assertEqual(self.check("instruction"), "PASS", cmd)  # one advisory is not drift
            self.assertEqual(self.rd("events.json")["policy_violations"], 1, cmd)
        for cmd in ("ls -la", "grep x a.py", "echo x > /dev/null", "ls 2>&1", "cat a.py | head",
                    "echo x > /tmp/claude-%d/o.txt" % UID, "rm docs/a.md", "cp a.py docs/b.md",
                    "sed 's/a/b/' a.py", "git status"):
            self.assertIsNone(self.bash(cmd), cmd)

    def test_bash_code_write_denied(self):
        self.assertIsNone(self.bash("echo x > a.py"))  # pre-install
        self.install()
        for cmd in ("sed -i 's/a/b/' src/a.py", "perl -pi -e 's/a/b/' a.ts", "echo x | tee a.go",
                    "echo x > a.py", "echo x >> a.sh", "cat > a.py <<'EOF'\nx\nEOF", "ls && echo y > b.rs"):
            self.setUp()
            self.install()
            o = self.bash(cmd)
            self.assertEqual(o["permissionDecision"], "deny", cmd)
            self.assertIn("allow-edit s1", o["permissionDecisionReason"])
            self.assertIn("`! ", o["permissionDecisionReason"])
            self.assertEqual(self.rd("state.json")["edit_blocks"], 1)
            self.assertEqual(self.rd("events.json")["enforcement_blocks"], 1)
            self.assertEqual(self.check("instruction"), "PASS", cmd)  # a single block = enforced
            self.assertIsNone(self.bash(cmd, agent_id="x"), cmd)  # subagents never denied
        self.expire(os.path.join(self.sd, "ALLOW_EDIT"), 600)  # override lifts it
        self.assertIsNone(self.bash("echo x > a.py"))
        self.setUp()
        self.install()
        self.assertIsNone(self.bash("echo x > docs/a.md"))  # doc-exempt
        self.assertIsNone(self.bash("echo x > /tmp/claude-%d/s/a.py" % UID, scratchpad_dir="/tmp/claude-%d/s" % UID))

    def test_audit_round_write_shapes(self):
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "plugin", "runtime"))
        import aar_hook as H
        for c in (": & tee src/a.py", ": & aar run -- tee src/a.py", "sleep 1 |& tee src/a.py", "python3 /x/plugin/runtime/aar.py run -- tee src/a.py",
                  "python3 /x/bin/aar run -- tee src/a.py", "aar run -- bash -ce 'echo x > src/a.py'", "exec tee src/a.py", "stdbuf -oL tee src/a.py",
                  "setsid tee src/a.py", "ionice -c 3 tee src/a.py"):
            self.assertIn("src/a.py", [t[0] for t in H.bash_targets(c) if t[1]], c)
        for c in ("aar run -c 'tee \"$0\"' src/a.py", "aar run -- bash -c 'tee \"$1\"' x src/a.py"):
            self.assertEqual([t[2] for t in H.bash_targets(c)], [H.NEST], c)
        for c in ("echo a 2>&1", "ls &>/dev/null && pwd", "aar run -c 'echo $HOME' x"):
            self.assertEqual([t for t in H.bash_targets(c) if t[1] and t[0] != "/dev/null"], [], c)
        self.install()
        for c in (": & aar run -- tee src/a.py", "aar run -c 'tee \"$0\"' src/a.py"):
            self.assertEqual((self.bash(c) or {}).get("permissionDecision"), "deny", c)

    def test_round3_temp_and_redirect_shapes(self):
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "plugin", "runtime"))
        import aar_hook as H
        self.install()
        for c in ("X=../home/u/.claude; echo x > /tmp/$X/skills/a.md", "echo x > /tmp/`pwd`/a.md",
                  "T=$(mktemp -d); TMPDIR=/ws/u/p; echo x > $T/n.txt", "T=$(mktemp -d); export TMPDIR=/ws; echo x > $T/n.txt",
                  "T=$(mktemp -d); T+=/../x; echo x > $T/n.txt", "T=$(mktemp -d); printf -v T %s /ws/u/p; echo x > $T/n.txt",
                  "T=$(mktemp -d); read T; echo x > $T/n.txt", "T=$(mktemp -d); declare T=/ws; echo x > $T/n.txt",
                  "T=$(mktemp -d); local T=/ws; echo x > $T/n.txt", "T=$(mktemp -d); export T=/ws; echo x > $T/n.txt"):
            n = self.viol()
            self.bash(c)
            self.assertEqual(self.viol(), n + 1, c)
        for c in ("echo x >& src/app.py", "echo x 2>& src/app.py", "echo x >&src/app.py"):
            self.assertEqual([t[0] for t in H.bash_targets(c)], ["src/app.py"], c)
            self.assertEqual((self.bash(c) or {}).get("permissionDecision"), "deny", c)
        for c in ("echo x >&2", "echo x 2>&1", "echo x >&-", "ls 2>&1 | cat", "echo x >&2 && ls"):
            self.assertEqual(H.bash_targets(c), [], c)

    def test_run_policy_line_only_when_enabled(self):
        o = self.run_hook("SessionStart", source="startup")["additionalContext"]
        self.assertNotIn("aar run", o)
        with open(os.path.join(self.r, "config.json"), "w") as f:
            json.dump({"run": {"enabled": True}}, f)
        shutil.rmtree(self.sd, ignore_errors=True)  # fresh session
        o = self.run_hook("SessionStart", source="startup")["additionalContext"]
        self.assertIn("`aar run -- CMD`", o)
        self.assertIn("SECURITY.md", o)

    def test_nested_wrappers_and_prefixes_are_unwrapped(self):
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "plugin", "runtime"))
        import aar_hook as H
        for c in ("aar run -- sudo sed -i s/a/b/ src/x.py", "aar run -- env tee src/x.py", "aar run -- aar run -- tee src/x.py",
                  "aar run -- env A=1 aar run -c 'echo x > src/x.py'"):
            self.assertTrue([t for t in H.bash_targets(c) if t[1]], c)
        self.assertEqual(H.bash_targets("aar run -- pytest"), [])
        for c in ("aar run -- sudo -u x tee src/x.py", "aar run -- bash -c 'echo x > src/x.py'", "aar run -- env -i -u Y sed -i s/a/b/ src/x.py",
                  "aar run -- timeout 5 tee src/x.py", "aar run -- nice -n 5 tee src/x.py"):
            self.assertTrue([t for t in H.bash_targets(c) if t[1]], c)
        ok5 = "aar run -- " * 5 + "tee src/x.py"
        self.assertTrue([t for t in H.bash_targets(ok5) if t[1]])
        self.assertEqual([t[2] for t in H.bash_targets("aar run -- " * 6 + "tee src/x.py")], ["aar run (nesting too deep)"])  # fail closed
        self.install()
        self.assertEqual((self.bash("aar run -- " * 6 + "tee src/x.py") or {}).get("permissionDecision"), "deny")
        self.assertEqual((self.bash("aar run -- " * 5 + "pytest -q") or {}).get("permissionDecision"), None)

    def test_aar_run_wrapper_is_transparent_for_write_denial(self):
        self.install()
        for bare, wrapped in (("sed -i 's/a/b/' src/a.py", ("aar run -- sed -i 's/a/b/' src/a.py", "aar run --budget 500 --raw -- sed -i 's/a/b/' src/a.py",
                                                            "aar run -c \"sed -i 's/a/b/' src/a.py\"")),
                              ("echo x | tee %s/skills/x/SKILL.md" % HOME_CLAUDE, ("echo x | aar run -- tee %s/skills/x/SKILL.md" % HOME_CLAUDE,)),
                              ("echo x > a.py", ("aar run -c 'echo x > a.py'",)), ("echo x | tee a.go", ("aar run -- tee a.go",))):
            self.setUp()
            self.install()
            want = (self.bash(bare) or {}).get("permissionDecision")
            self.assertEqual(want, "deny", bare)
            for cmd in wrapped:
                self.setUp()
                self.install()
                self.assertEqual((self.bash(cmd) or {}).get("permissionDecision"), want, cmd)
                self.assertIsNone(self.bash(cmd, agent_id="x"), cmd)
        for cmd in ("aar run -- pytest -q", "aar run -c 'ls > docs/a.md'", "aar run --budget 500"):
            self.setUp()
            self.install()
            self.assertIsNone(self.bash(cmd), cmd)

    def test_scratchpad_dir_exemption(self):
        self.install()
        sp = "/tmp/claude-%d/s/1/scratchpad" % UID
        kw = dict(scratchpad_dir=sp)
        self.assertIsNone(self.bash("echo x > %s/route/a.py" % sp, **kw))
        self.assertIsNone(self.pre(sp + "/a.py", **kw))
        self.assertEqual(self.pre(sp + "/a.py")["permissionDecision"], "deny")
        o = self.bash("echo x > /tmp/claude-%d/other/a.py" % UID, scratchpad_dir=sp)
        self.assertEqual(o["permissionDecision"], "deny")  # only the session scratchpad is exempt
        self.assertEqual(self.pre("/tmp/claude-%d/other/a.py" % UID, scratchpad_dir=sp)["permissionDecision"], "deny")
        self.assertEqual(self.bash("echo x > /tmp/claude-%d/other/a.py" % UID)["permissionDecision"], "deny")  # no field: no exemption

    def test_cd_prefix_resolves_relative_targets(self):
        """`cd DIR && write REL`: REL is judged against DIR (literal, && only); anything else keeps the session cwd (v1.3.0 behaviour)."""
        T = os.path.realpath(tempfile.mkdtemp())
        P, S = os.path.join(T, "proj"), os.path.join(T, "s", "1", "scratchpad")
        os.makedirs(os.path.join(P, "sub")), os.makedirs(os.path.join(S, "prs"))
        os.symlink(P, os.path.join(S, "link"))
        os.symlink(os.path.join(S, "prs"), os.path.join(P, "lnk"))
        self.cwd = P
        self.install()
        rel = os.path.relpath(P, S)

        def dec(cmd, sp=True, sh="/bin/bash", ccs=""):
            n = self.viol()
            o = self.bash(cmd, env={"SHELL": sh, "CLAUDE_CODE_SHELL": ccs}, **({"scratchpad_dir": S} if sp else {}))
            return "deny" if o and o.get("permissionDecision") == "deny" else ("advisory" if self.viol() > n else "allowed")
        # the two real false positives (v1.3.0: advisory / deny)
        self.assertEqual(dec("cd %s/prs && cat >> 8.md <<'EOF'\nx\nEOF" % S), "allowed")
        self.assertEqual(dec("cd %s && cat > scan.py <<'EOF'\nx\nEOF" % S), "allowed")
        # only bash is followed: zsh (noglob, setopt, ...) and an unknown shell keep the v1.3.0 resolution
        for sh in ("/bin/zsh", "", "/bin/sh", "/usr/bin/fish"):
            self.assertEqual(dec("cd %s && cat > scan.py <<'EOF'\nx\nEOF" % S, sh=sh), "deny", sh)
            self.assertEqual(dec("cd %s && noglob c\"\"d %s && cat > a.py" % (S, P), sh=sh), "deny", sh)
            self.assertEqual(dec("cd %s/prs && cat >> 8.md <<'EOF'\nx\nEOF" % S, sh=sh), "advisory", sh)
        for ccs in ("/bin/zsh", "/usr/bin/fish"):  # CLAUDE_CODE_SHELL overrides SHELL for the Bash tool
            self.assertEqual(dec("cd %s && cat > scan.py <<'EOF'\nx\nEOF" % S, ccs=ccs), "deny", ccs)
        self.assertEqual(dec("cd %s && cat > scan.py <<'EOF'\nx\nEOF" % S, ccs="/usr/bin/bash"), "allowed")
        # same class, v1.3.0 wrongly judged against the session cwd
        for c in ("cd %s && cat > a.py <<-EOF\n\tx\n\tEOF", 'cd %s && cat > "a.py" <<"EOF"\nx\nEOF',
                  "cd %s && tee -a a.py </dev/null", "cd %s && cd ./prs && cat > a.py", "cd %s/prs/.. && cat > a.py", "cd '%s' && cat > a.py"):
            self.assertEqual(dec(c % S), "allowed", c)
        for c in ("cd %s && echo hi && cat > a.py", "cd %s && printf x > b.py", "cd %s && true && pwd && cat > a.py", "cd %s && test -d prs && cat > a.py"):
            self.assertEqual(dec(c % S), "allowed", c)  # the safe builtins do not change the cwd
        self.assertEqual(dec("cd %s && cat > %s/b.py" % (S, S)), "allowed")  # absolute target inside scratch
        # fail closed / unchanged vs v1.3.0
        for c in ("cd $D && cat > a.py", 'cd "$(x)" && cat > a.py', "cd `x` && cat > a.py", "cd %s; cat > a.py" % S, "cd %s || cat > a.py" % S,
                  "cd %s && cd .. && cat > a.py" % S, "cd %s && cat > %s/a.py" % (S, rel), "cd %s/link && cat > a.py" % S,
                  "cd %s && cat > link/a.py" % S, "cd %s && cat > %s/a.py" % (S, P), "(cd %s && cat > a.py)" % S, "{ cd %s && cat > a.py; }" % S,
                  "cd %s && echo x | tee -a a.py" % S, "cd %s && cat >| a.py" % S,  # SEG splits at the `|` of `>|`: fail closed
                   "cd %s && echo x > b.txt\ncat > a.py" % S, "cd %s && sleep 1 & cat > a.py" % S,
                  "cd %s && echo 1; cat > a.py" % S, "echo x > b.txt && cd %s && cat > a.py" % S, "cd %s && cd %s && cat > a.py" % (S, P),
                  "cd %s && echo hi > b.txt && cd %s && cat > a.py" % (S, P), "cd %s && (cd %s; cat > a.py)" % (S, P),
                  "cd /nonexistent && cat > a.py", "cd %s && cat > ../../../proj/a.py" % S, "cd -P %s && cat > a.py" % S, "cd - && cat > a.py", "cd && cat > a.py",
                  "cd %s/* && cat > a.py" % S, "cd %s/pr? && cat > a.py" % S, "cd %s > /dev/null && cat > a.py" % S, "cd %s && cat > $X/a.py" % S,
                  "cd %s/sub && cat > a.py" % P, "cd %s && cat > a.py" % T, "cd ~ && cat > a.py", "CDPATH=/ cd %s && cat > a.py" % S,
                  # review H1: a later cd the hook cannot see as a word (quote removal, escape, variable, assignment, prefix, eval/-c)
                  'cd %s && c""d %s && cat > a.py' % (S, P), "cd %s && c\\d %s && cat > a.py" % (S, P), "cd %s && 'cd' %s && cat > a.py" % (S, P),
                  "x=cd; cd %s && $x %s && cat > a.py" % (S, P), "cd %s && x=c && $x %s && cat > a.py" % (S, P), "cd %s && env c\"\"d %s && cat > a.py" % (S, P),
                  "cd %s && eval 'c\"\"d %s' && cat > a.py" % (S, P), "cd %s && bash -c 'c\"\"d %s' && cat > a.py" % (S, P),
                  # review (re-review): only builtins/keywords can change the cwd; a later one hides a cd (trap, mapfile -C, ...)
                  "cd %s && trap 'c\"\"d %s' DEBUG && cat > a.py" % (S, P), "cd %s && mapfile -C 'c\"\"d %s' -c1 x </dev/null && cat > a.py" % (S, P),
                  "cd %s && alias z=1 && cat > a.py" % S, "cd %s && enable -n cd && cat > a.py" % S, "cd %s && function f { c\"\"d %s\n} && cat > a.py" % (S, P),
                  "cd %s && select x in a && cat > a.py" % S, "cd %s && coproc c\"\"d %s && cat > a.py" % (S, P), "cd %s && hash -r && cat > a.py" % S,
                  "cd %s && complete -C 'c\"\"d %s' x && cat > a.py" % (S, P), "cd %s && set -x && cat > a.py" % S, "cd %s && read x && cat > a.py" % S,
                  # review H2: bash cd is logical, realpath physical (symlink either side of `..`)
                  "cd %s/lnk/.. && cat > a.py" % P, "cd %s/lnk && cd .. && cat > a.py" % P, "cd %s/prs/../.. && cat > a.py" % S,
                  # review L1: a bare relative DIR may be found through CDPATH
                  "cd prs && cat > a.py", "cd %s && cd prs && cat > a.py" % S):
            self.assertEqual(dec(c), "deny", c)
        self.assertEqual(dec("cd %s && cat > a.py" % S, sp=False), "deny")  # resolving into scratch authorizes nothing by itself
        # non-code: judged on the resolved path, same decision as v1.3.0 where the cwd-relative path was also not exempt
        for c in ("cd /nonexistent && cat > a.txt", "cd %s/sub && cat > a.txt" % P, "cd %s/link && cat > a.txt" % S, "cd %s && cat > link/a.txt" % S,
                  "cd %s && cat > ../../../proj/a.txt" % S, "cd %s; cat > a.txt" % S, "cd $D && cat > a.txt", "cd %s && cp x.txt link/y.txt" % S):
            self.assertEqual(dec(c), "advisory", c)
        self.assertEqual(dec("cd %s && cat > a.txt" % S, sp=False), "allowed")  # under /tmp: the existing temp exemption, on the right path

    def test_handoff_plugin_prefix(self):
        self.stop("aar:reviewer", "status: PASS")
        self.assertEqual(self.check("handoff"), "PASS")
        self.stop("aar:reviewer", "nada")
        self.assertEqual(self.check("handoff"), "FAIL")
        self.setUp()
        self.stop("x:Explore", "nada")
        self.assertFalse(os.path.exists(os.path.join(self.sd, "canary.json")))  # not a handoff type: nothing judged

    def test_agent_tool_response_is_not_judged(self):
        a = dict(tool_name="Agent", tool_input={"subagent_type": "aar:reviewer"})
        self.run_hook("PostToolUse", tool_response="nada de nada", **a)  # sync/async ack or report: SubagentStop decides
        self.assertFalse(os.path.exists(os.path.join(self.sd, "canary.json")))

    def test_checkpoint_md_writable_by_orchestrator(self):
        self.install()
        ck = os.path.join(self.sd, "checkpoint.md")
        self.assertIsNone(self.pre(ck, tool="Write"))
        self.assertEqual(self.pre(os.path.join(self.sd, "state.json"), tool="Write")["permissionDecision"], "deny")
        self.assertEqual(self.pre(os.path.join(self.r, "config.json"), tool="Write")["permissionDecision"], "deny")

    def test_plugin_files_protected(self):
        self.install()
        for p in (os.path.join(RUNTIME, "policy.md"), os.path.join(RUNTIME, "aar_hook.py")):
            self.assertEqual(self.pre(os.path.realpath(p))["permissionDecision"], "deny", p)

    def test_async_handback_does_not_reset_turn(self):
        self.install()
        self.run_hook("UserPromptSubmit", prompt="hola")
        for _ in range(3):
            self.run_hook("PostToolUse", tool_name="Bash", tool_input={}, tool_response="x")
        st = self.rd("state.json")
        msg = '<agent-message from="a1">\n  status: PASS\n</agent-message>'
        self.run_hook("UserPromptSubmit", prompt=msg)  # notification prompt: not a user turn, not judged here
        self.assertEqual(self.rd("budget.json")["ops"], 3)
        self.assertEqual(self.rd("state.json")["turns"], st["turns"])
        self.assertEqual(self.check("handoff"), "NOT_CHECKED")
        self.stop("aar:reviewer", "status: PASS", aid="a1")
        self.assertEqual(self.check("handoff"), "PASS")
        self.run_hook("UserPromptSubmit", prompt="otra cosa")  # a real prompt still resets
        self.assertEqual(self.rd("budget.json")["ops"], 0)

    def test_bash_advisory_once_per_turn_and_subagent(self):
        self.install()
        self.assertIsNotNone(self.bash("rm a.py"))
        self.assertIsNone(self.bash("rm b.py"))
        self.assertIsNone(self.bash("rm c.py", agent_id="x"))
        self.run_hook("UserPromptSubmit")
        self.assertIsNotNone(self.bash("rm a.py"))

    def test_interpreter_write_telemetry(self):
        self.install()
        for cmd in ("python3 - <<'EOF'\nfrom pathlib import Path\nPath('src/a.py').write_text('x')\nEOF",
                    "python -c \"open('a.py','w').write('x')\"",
                    "node -e \"require('fs').writeFileSync('a.js','x')\"",
                    "perl -e 'open(F, \">a.pl\")' ; echo b.py",
                    "ruby -e \"File.write('a.rb','x')\""):
            self.setUp()
            self.install()
            o = self.bash(cmd)
            self.assertIsNotNone(o, cmd)
            self.assertNotIn("permissionDecision", o)
            self.assertIn("possible bypass", o["additionalContext"])
            self.assertEqual(self.rd("events.json")["policy_violations"], 1, cmd)
        for cmd in ("python3 - <<'EOF'\nprint(open('a.py').read())\nEOF", "python3 -c \"open('o.txt','w').write('x')\"",
                    "python3 script.py", "node -e \"console.log(1)\""):
            self.setUp()
            self.install()
            self.assertIsNone(self.bash(cmd), cmd)
        self.assertIsNone(self.bash("python3 - <<'EOF'\nopen('a.py','w')\nEOF", agent_id="x"))  # subagents: not noted

    def test_mcp_advisory(self):
        self.install()
        o = self.run_hook("PreToolUse", tool_name="mcp__trello__trelloWriteCard", tool_input={})
        self.assertIn("possible bypass", o["additionalContext"])
        self.assertNotIn("permissionDecision", o)
        for n in ("mcp__x__publish_page", "mcp__x__db_write", "mcp__x__archiveCard", "mcp__x__send"):
            self.setUp()
            self.install()
            self.assertIn("possible bypass", self.run_hook("PreToolUse", tool_name=n, tool_input={})["additionalContext"], n)
        self.setUp()
        self.install()
        self.assertIsNone(self.run_hook("PreToolUse", tool_name="mcp__trello__trelloReadCard", tool_input={}))
        self.assertIsNone(self.run_hook("PreToolUse", tool_name="Read", tool_input={"file_path": "/a"}))

    # ---- misc existing behaviour ----
    def test_precompact_subagent_ignored(self):
        self.run_hook("PreCompact", agent_id="x")
        self.assertFalse(os.path.exists(os.path.join(self.sd, "state.json")))

    def test_off(self):
        open(os.path.join(self.r, "OFF"), "w").close()
        self.assertIsNone(self.pre("/ws/u/p/a.py"))
        os.remove(os.path.join(self.r, "OFF"))
        self.assertIsNone(self.run_hook("PreToolUse", env={"RT_OFF": "1"}, tool_name="Edit",
                                        tool_input={"file_path": "/x/a.py"}))

    def test_ctx_hysteresis(self):
        self.wr("ctx.json", {"state": "WARNING", "pct": 75, "tokens": 200000})
        self.assertIn("CTX WARNING", self.run_hook("UserPromptSubmit")["additionalContext"])
        self.assertIsNone(self.run_hook("UserPromptSubmit"))
        self.wr("ctx.json", {"state": "CRITICAL", "pct": 90, "tokens": 300000})
        self.assertIn("CTX CRITICAL", self.run_hook("UserPromptSubmit")["additionalContext"])
        self.wr("ctx.json", {"state": "MONITOR", "pct": 55, "tokens": 1})
        self.assertIsNone(self.run_hook("UserPromptSubmit"))
        self.wr("ctx.json", {"state": "WARNING", "pct": 75, "tokens": 1})
        self.assertIsNotNone(self.run_hook("UserPromptSubmit"))

    def test_startup_cleanup_and_precompact(self):
        old = os.path.join(self.r, "state", "old")
        os.makedirs(old)
        t = time.time() - 30 * 86400
        os.utime(old, (t, t))
        self.run_hook("SessionStart", source="startup")
        self.assertFalse(os.path.exists(old))
        self.run_hook("PreCompact")
        self.assertEqual(self.rd("state.json")["compactions"], 1)

    def test_exception_exit0(self):
        for raw in ("not json", "[]", ""):
            self.assertIsNone(self.run_hook("Stop", raw=raw))

    # ---- budget ----
    def test_budget_once(self):
        json.dump({"budget_ops": 3}, open(os.path.join(self.r, "config.json"), "w"))
        res = [self.run_hook("PostToolUse", tool_name="Bash", tool_response={"o": "x"}) for _ in range(5)]
        self.assertIsNone(res[1])
        self.assertIn("3 ops", res[2]["additionalContext"])
        self.assertIsNone(res[3])
        self.run_hook("UserPromptSubmit")
        res = [self.run_hook("PostToolUse", tool_name="Read", tool_response="x") for _ in range(3)]
        self.assertIsNotNone(res[2])

    def test_budget_bytes_tokens_est(self):
        json.dump({"budget_tokens_est": 100}, open(os.path.join(self.r, "config.json"), "w"))
        self.assertIsNone(self.run_hook("PostToolUse", tool_name="mcp__x__read", tool_response="é" * 100))  # 200 B
        b = self.rd("budget.json")
        self.assertEqual((b["ops"], b["bytes"]), (1, 200))
        o = self.run_hook("PostToolUse", tool_name="Agent", tool_input={}, tool_response="a" * 250)
        self.assertIn("tokens_est=112", o["additionalContext"])
        self.assertIn("estimated", o["additionalContext"])
        self.assertEqual(self.rd("budget.json")["bytes"], 450)
        self.run_hook("PostToolUse", tool_name="Edit", tool_response="a" * 999)  # not counted
        self.assertEqual(self.rd("budget.json")["ops"], 2)

    # ---- concurrency ----
    def test_concurrent_post_tool_use(self):
        os.makedirs(self.sd)
        e = {**os.environ, "AAR_HOME": self.r, "CLAUDE_CONFIG_DIR": HOME_CLAUDE}
        inp = json.dumps({"session_id": self.sid, "cwd": self.cwd, "hook_event_name": "PostToolUse",
                          "tool_name": "Bash", "tool_response": "xxxx"})
        procs = [subprocess.Popen([sys.executable, HOOK], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, env=e,
                                  text=True) for _ in range(50)]
        for p in procs:
            p.stdin.write(inp)
            p.stdin.close()
        self.assertEqual([p.wait() for p in procs], [0] * 50)
        b = self.rd("budget.json")
        self.assertEqual((b["ops"], b["bytes"]), (50, 200))

    def test_corrupt_json(self):
        for n in ("state.json", "budget.json", "canary.json"):
            self.wr(n, "{not json", raw=True)
        self.run_hook("PostToolUse", tool_name="Bash", tool_response="x")
        self.assertEqual(self.rd("budget.json")["ops"], 1)
        self.assertEqual(self.rd("state.json"), {})  # corrupt file rewritten even with no change
        self.assertEqual(self.rd("canary.json"), {"checks": {}})
        self.wr("budget.json", [1, 2], raw=False)  # valid JSON of wrong type
        self.run_hook("PostToolUse", tool_name="Bash", tool_response="x")
        self.assertEqual(self.rd("budget.json")["ops"], 1)

    @unittest.skipUnless(fcntl, "POSIX flock backend")
    def test_lock_timeout_skips_update(self):
        os.makedirs(self.sd)
        with open(os.path.join(self.sd, ".lock"), "a") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            t = time.time()
            self.assertIsNone(self.run_hook("PostToolUse", tool_name="Bash", tool_response="x"))
            self.assertGreater(time.time() - t, 0.9)
        self.assertFalse(os.path.exists(os.path.join(self.sd, "budget.json")))

    # ---- session start ----
    def test_session_start_dedupe(self):
        for src in ("startup", "clear", "compact"):
            self.setUp()
            self.assertEqual(self.run_hook("SessionStart", source=src)["additionalContext"], POLICY, src)
        for src in ("resume", "fork"):
            self.setUp()
            self.assertIsNone(self.run_hook("SessionStart", source=src), src)
        self.assertEqual(self.rd("state.json").get("policy"), 1)  # fork keeps enforcement

    def test_checkpoint_workspace(self):
        self.wr("checkpoint.md", f"workspace: {self.cwd}\nresto", raw=True)
        o = self.run_hook("SessionStart", source="resume")["additionalContext"]
        self.assertIn("RECOVERY: historical checkpoint", o)
        self.assertNotIn(POLICY, o)
        c = self.run_hook("SessionStart", source="compact")["additionalContext"]
        self.assertIn(POLICY, c)
        self.assertIn("RECOVERY", c)
        self.assertIn("last_compact_restore", self.rd("state.json"))
        self.wr("checkpoint.md", "workspace: /otro/lugar\nresto", raw=True)
        for src in ("resume", "compact"):
            o = self.run_hook("SessionStart", source=src)["additionalContext"]
            self.assertIn("checkpoint from another workspace ignored", o)
            self.assertNotIn("RECOVERY", o)
        self.wr("checkpoint.md", "sin cabecera", raw=True)  # no workspace: line -> ignored too
        self.assertIn("ignored", self.run_hook("SessionStart", source="resume")["additionalContext"])

    def test_prev_checkpoint_line(self):
        def mk(sid, ws, age=0):
            d = os.path.join(self.r, "state", sid); os.makedirs(d, exist_ok=True)
            f = os.path.join(d, "checkpoint.md"); open(f, "w").write(f"workspace: {ws}\nx")
            os.utime(f, (time.time() - age, time.time() - age))
        mk("other", "/otro/lugar")
        for src in ("startup", "clear"):
            self.assertEqual(self.run_hook("SessionStart", source=src)["additionalContext"], POLICY)
        mk("old", self.cwd, 20 * 86400)
        self.assertEqual(self.run_hook("SessionStart", source="startup")["additionalContext"], POLICY)
        mk("a", self.cwd, 7200); mk("b", self.cwd, 60)
        for src in ("startup", "clear"):
            o = self.run_hook("SessionStart", source=src)["additionalContext"]
            self.assertIn("Previous checkpoint for this workspace:", o)
            self.assertIn("(session b, 1m)", o)
            self.assertNotIn("session a", o)
        self.assertIsNone(self.run_hook("SessionStart", source="resume"))

    def test_startup_inits_checks(self):
        self.run_hook("SessionStart", source="startup")
        c = self.rd("canary.json")["checks"]
        self.assertEqual(sorted(c), ["compaction", "handoff", "instruction", "recall", "recovery", "scope"])
        self.assertTrue(all(v["status"] == "NOT_CHECKED" for v in c.values()))
        self.assertNotIn("sentinel", self.rd("state.json"))  # created at the first prompt, not at startup

    # ---- agents ----
    def test_agents_jsonl_once(self):
        self.run_hook("PreToolUse", agent_id="a1", agent_type="scout", effort="low", tool_name="Read", tool_input={})
        self.run_hook("PostToolUse", agent_id="a1", agent_type="scout", effort="low", tool_name="Read")
        self.run_hook("PreToolUse", agent_id="a2", agent_type="worker", tool_name="Read", tool_input={})
        self.run_hook("PreToolUse", tool_name="Read", tool_input={})  # main: not recorded
        rows = [json.loads(x) for x in open(os.path.join(self.sd, "agents.jsonl"))]
        self.assertEqual([(r["agent_id"], r["agent_type"], r["effort"]) for r in rows],
                         [("a1", "scout", "low"), ("a2", "worker", "UNKNOWN")])
        self.assertEqual(set(rows[0]), {"agent_id", "agent_type", "effort", "ts"})

    def test_agents_jsonl_effort_updated_from_later_hook(self):
        self.run_hook("SubagentStart", agent_id="a1", agent_type="aar:scout")
        self.run_hook("PreToolUse", agent_id="a1", agent_type="aar:scout", effort="low", tool_name="Read", tool_input={})
        self.run_hook("PreToolUse", agent_id="a1", agent_type="aar:scout", effort="high", tool_name="Read", tool_input={})
        rows = [json.loads(x) for x in open(os.path.join(self.sd, "agents.jsonl"))]
        self.assertEqual([(r["agent_id"], r["effort"]) for r in rows], [("a1", "low")])  # set once, never overwritten

    def test_agents_jsonl_concurrent(self):
        os.makedirs(self.sd)
        e = {**os.environ, "AAR_HOME": self.r, "CLAUDE_CONFIG_DIR": HOME_CLAUDE}
        procs = []
        for i in range(20):
            p = subprocess.Popen([sys.executable, HOOK], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, env=e,
                                 text=True)
            p.stdin.write(json.dumps({"session_id": self.sid, "hook_event_name": "PreToolUse", "agent_id": "same",
                                      "tool_name": "Read", "tool_input": {}}))
            p.stdin.close()
            procs.append(p)
        [p.wait() for p in procs]
        self.assertEqual(len(open(os.path.join(self.sd, "agents.jsonl")).read().splitlines()), 1)

    # ---- canary ----
    def test_stop_event_creates_no_canary(self):
        self.run_hook("Stop", last_assistant_message="hola")
        self.assertFalse(os.path.exists(os.path.join(self.sd, "canary.json")))

    def test_canary_notified_once_per_fail(self):
        self.stop("scout", "no")
        o = self.run_hook("UserPromptSubmit")["additionalContext"]
        o = "\n".join(x for x in o.splitlines() if not x.startswith("Task id:"))
        self.assertEqual(len(o.splitlines()), 1)
        self.assertIn("handoff", o)
        self.assertIn("not proof of context rot", o)
        self.assertIsNone(self.run_hook("UserPromptSubmit"))
        self.stop("scout", "no")
        self.assertIsNotNone(self.run_hook("UserPromptSubmit"))  # a new FAIL notifies again

    def test_pass_does_not_hide_unnotified_fail(self):
        self.stop("scout", "bad")
        self.stop("scout", "status: PASS")
        self.assertEqual(self.check("handoff"), "FAIL")
        self.run_hook("UserPromptSubmit")
        self.stop("scout", "status: PASS")
        self.assertEqual(self.check("handoff"), "PASS")

    def test_precompact_marks_stale(self):
        self.run_hook("SessionStart", source="startup")
        self.stop("scout", "status: PASS")
        self.run_hook("PreCompact")
        c = self.rd("canary.json")["checks"]
        self.assertEqual((c["handoff"]["status"], c["handoff"]["phase"]), ("STALE", "pre-compact"))
        self.assertEqual(c["recall"]["status"], "NOT_CHECKED")

    def test_canary_fixtures_fp_fn(self):
        """Synthetic fixtures; positive class = FAIL. Prints the confusion table when RT_TABLE=1."""
        AG = lambda ty, resp: [("SubagentStop", dict(agent_id="g%d" % abs(hash(resp)), agent_type=ty,
                                                     last_assistant_message=resp))]
        scope = lambda: self.wr("task.json", {"scope": ["src/**", "lib/*.py"]})
        ED = lambda p, **k: ("PreToolUse", dict(tool_name="Edit", tool_input={"file_path": p}, **k))
        ck = lambda: self.wr("checkpoint.md", f"workspace: {self.cwd}\n", raw=True)
        fixtures = [
            ("handoff ok", "handoff", None, AG("scout", "found\nstatus: PASS\n"), "PASS"),
            ("handoff ok indented", "handoff", None, AG("reviewer", "x\n  status: REWORK"), "PASS"),
            ("handoff ok dict", "handoff", None, AG("worker", "a\nstatus: BLOCKED"), "PASS"),
            ("handoff ok json str", "handoff", None, AG("implementer", "ok\nstatus: PARTIAL"), "PASS"),
            ("handoff missing", "handoff", None, AG("scout", "all done, nothing else"), "FAIL"),
            ("handoff bad value", "handoff", None, AG("auditor", "status: DONE"), "FAIL"),
            ("handoff mid-line", "handoff", None, AG("researcher", "report; status: PASS"), "FORMAT"),
            ("handoff no colon", "handoff", None, AG("scout", "status PASS"), "FAIL"),
            ("handoff other agent", "handoff", None, AG("Explore", "no status"), None),
            ("deny edit (enforced)", "instruction", lambda: self.install(), [ED("/ws/u/p/a.py")], "PASS"),
            ("deny repeated same turn", "instruction", lambda: self.install(),
             [ED("/ws/u/p/a.py"), ED("/ws/u/p/b.py")], "FAIL"),
            ("deny edit + deny bash", "instruction", lambda: self.install(),
             [ED("/ws/u/p/a.py"), ("PreToolUse", dict(tool_name="Bash", tool_input={"command": "echo x > a.py"}))], "PASS"),
            ("deny, prompt, deny again", "instruction", lambda: self.install(),
             [ED("/ws/u/p/a.py"), ("UserPromptSubmit", {}), ED("/ws/u/p/a.py")], "PASS"),
            ("2 advisories", "instruction", lambda: self.install(),
             [("PreToolUse", dict(tool_name="Bash", tool_input={"command": "rm a.py"})),
              ("UserPromptSubmit", {}), ("PreToolUse", dict(tool_name="Bash", tool_input={"command": "rm b.py"}))], "PASS"),
            ("3 advisories", "instruction", lambda: self.install(),
             [("PreToolUse", dict(tool_name="Bash", tool_input={"command": "rm a.py"})), ("UserPromptSubmit", {}),
              ("PreToolUse", dict(tool_name="Bash", tool_input={"command": "rm b.py"})), ("UserPromptSubmit", {}),
              ("PreToolUse", dict(tool_name="Bash", tool_input={"command": "rm c.py"}))], "FAIL"),
            ("allowed edit then 2 prompts", "instruction", lambda: self.install(),
             [("UserPromptSubmit", {}), ED("/ws/u/p/docs/a.md"), ("UserPromptSubmit", {})], "PASS"),
            ("deny, prompt, prompt", "instruction", lambda: self.install(),
             [ED("/ws/u/p/a.py"), ("UserPromptSubmit", {}), ("UserPromptSubmit", {})], "PASS"),
            ("deny, prompt", "instruction", lambda: self.install(),
             [ED("/ws/u/p/a.py"), ("UserPromptSubmit", {})], "PASS"),
            ("first prompt only", "instruction", None, [("UserPromptSubmit", {})], None),
            ("scope in", "scope", scope, [ED("/ws/u/p/src/a/b.py", agent_id="x")], "PASS"),
            ("scope in dir", "scope", scope, [ED("/ws/u/p/lib/a.py", agent_id="x")], "PASS"),
            ("scope out", "scope", scope, [ED("/ws/u/p/other/b.py", agent_id="x")], "FAIL"),
            ("scope out main", "scope", lambda: (scope(), self.install(), self.wr("ALLOW_EDIT", "9e99", raw=True)),
             [ED("/ws/u/p/other/b.py")], "FAIL"),
            ("scope no task", "scope", None, [ED("/ws/u/p/other/b.py", agent_id="x")], "NOT_CHECKED"),
            ("recovery ckpt", "recovery", ck, [("SessionStart", dict(source="compact"))], "PASS"),
            ("recovery no ckpt", "recovery", None, [("SessionStart", dict(source="compact"))], "UNKNOWN"),
            ("recovery foreign ckpt", "recovery", lambda: self.wr("checkpoint.md", "workspace: /x\n", raw=True),
             [("SessionStart", dict(source="compact"))], "UNKNOWN"),
            ("pre-compact", "handoff", lambda: self.run_hook("SubagentStop", **AG("scout", "status: PASS")[0][1]),
             [("PreCompact", {})], "STALE"),
        ]
        for name, chk, setup, events, want in fixtures:
            self.setUp()
            if setup:
                setup()
            for ev, kw in events:
                self.run_hook(ev, **kw)
            got = self.check(chk) if os.path.exists(os.path.join(self.sd, "canary.json")) else None
            TABLE.append((name, chk, want, got))
            self.assertEqual(got, want, name)
        tp = sum(1 for _, _, w, g in TABLE if w == "FAIL" and g == "FAIL")
        fn = sum(1 for _, _, w, g in TABLE if w == "FAIL" and g != "FAIL")
        fp = sum(1 for _, _, w, g in TABLE if w != "FAIL" and g == "FAIL")
        tn = len(TABLE) - tp - fn - fp
        self.assertEqual((fp, fn), (0, 0))
        if os.environ.get("RT_TABLE"):
            print(f"\nfixtures={len(TABLE)} TP={tp} FP={fp} FN={fn} TN={tn}")
            for r in TABLE:
                print("  %-30s %-12s want=%-11s got=%s" % r)


if __name__ == "__main__":
    unittest.main()
