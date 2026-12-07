"""Communication modes, recall canary, SubagentStop handoffs, SendMessage reuse, statusline shim. No model calls."""
import json, os, re, subprocess, sys, unittest

from test_portability import Base, RUNTIME, AAR, ROOT

POLICY_PATH = os.path.join(RUNTIME, "policy.md")
ID_RE = re.compile(r"AAR-T-[0-9a-f]{6}")
HDR = {"status": "status: PASS\nsummary: ok"}


class H(Base):
    """Hook runner that returns parsed hookSpecificOutput (or None)."""

    def run_(self, ev, **kw):
        r = self.hook(ev, **kw)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)["hookSpecificOutput"] if r.stdout.strip() else None

    def put_cfg(self, data):
        os.makedirs(self.h, exist_ok=True)
        with open(os.path.join(self.h, "config.json"), "w") as f:
            json.dump(data, f)

    def check(self, name):
        return self.state("canary.json")["checks"].get(name, {}).get("status")

    def detail(self, name):
        return self.state("canary.json")["checks"][name]["detail"]

    def first_prompt(self):
        o = self.run_("UserPromptSubmit", prompt="hacé X")
        return ID_RE.search(o["additionalContext"]).group(0)

    def stop(self, ty, text, aid="a1", **kw):
        return self.run_("SubagentStop", agent_id=aid, agent_type=ty, last_assistant_message=text, **kw)

    def events(self):
        return self.state("events.json")


class Modes(H):
    def start(self, ty):
        o = self.run_("SubagentStart", agent_id="a1", agent_type=ty)
        return o["additionalContext"] if o else None

    def test_default_roles(self):
        self.assertIn("Compact report", self.start("aar:scout"))
        self.assertIn("Compact report", self.start("aar:worker"))
        self.assertIn("Compact report", self.start("aar:researcher"))
        self.assertIn("Compact report", self.start("aar:implementer"))
        self.assertIn("Compact report", self.start("aar:reviewer"))
        self.assertIn("Precision first", self.start("aar:auditor"))

    def test_caveman_is_configurable(self):
        self.put_cfg({"communication": {"modes": {"scout": "caveman"}}})
        cav = self.start("aar:scout")
        self.assertIn("Respond terse like smart caveman", cav)
        self.assertNotIn("name: caveman", cav)  # frontmatter stripped

    def test_every_mode_preserves_payload_and_lists_mode(self):
        for mode in ("compact", "caveman", "caveman-lite", "precision"):
            self.put_cfg({"communication": {"modes": {"reviewer": mode}}})
            t = self.start("aar:reviewer")
            for w in ("code", "commands", "SQL", "paths", "hashes", "ids", "errors", "metrics",
                      "test results", "constraints", "evidence", "criteria"):
                self.assertIn(w, t, (mode, w))
            self.assertTrue(t.startswith(f"Response mode: {mode}\n"), mode)
            self.assertEqual(t.count(f"Response mode: {mode}"), 1)

    def test_normal_and_foreign_agents_get_nothing(self):
        self.put_cfg({"communication": {"modes": {"scout": "normal"}}})
        self.assertIsNone(self.start("aar:scout"))
        self.assertIsNone(self.start("Explore"))
        self.assertIsNone(self.start("x:scout"))
        self.assertIsNone(self.start("aar:nonexistent"))

    def test_invalid_mode_falls_back_to_compact_with_clear_message(self):
        self.put_cfg({"communication": {"modes": {"auditor": "pirata"}}})
        self.assertIn("Compact report", self.start("aar:auditor"))
        r = self.cli("config", "validate")
        self.assertEqual(r.returncode, 1)
        self.assertIn("invalid mode 'pirata'", r.stdout)
        self.assertIn("compact is used", r.stdout)
        os.remove(os.path.join(self.h, "config.json"))
        r = self.cli("config", "set", "communication.modes.scout", "pirata")
        self.assertEqual(r.returncode, 2)
        self.assertIn("normal|compact|caveman|caveman-lite|precision", r.stderr)
        self.assertEqual(self.cli("config", "set", "communication.modes.scout", "precision").returncode, 0)
        self.assertIn("Precision first", self.start("aar:scout"))

    def test_orchestrator_mode_only_in_policy_block(self):
        o = self.run_("SessionStart", source="startup")["additionalContext"]
        with open(POLICY_PATH, encoding="utf-8") as f:
            pol = f.read().replace("{{DETAIL}}", os.path.join(os.path.abspath(RUNTIME), "policy-detail.md"))
        self.assertEqual(o, pol)  # default orchestrator mode = normal: nothing added
        self.put_cfg({"communication": {"modes": {"orchestrator": "compact"}}})
        o = self.run_("SessionStart", source="startup")["additionalContext"]
        self.assertTrue(o.startswith(pol))
        self.assertEqual(o.count("Compact report"), 1)
        self.assertIsNone(self.run_("SessionStart", source="resume"))  # resume already carries it

    def test_budget_default_startup_block(self):
        o = self.run_("SessionStart", source="startup")["additionalContext"]
        self.assertLessEqual(len(o.encode()), 2400, len(o.encode()))  # +effort wording in 1.3.1
        with open(POLICY_PATH, "rb") as f:
            self.assertLessEqual(len(f.read()), 2300)

    def test_missing_mode_file_falls_back(self):
        import shutil, tempfile
        d = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, d, True)
        shutil.copytree(os.path.join(ROOT, "plugin"), os.path.join(d, "plugin"))
        os.remove(os.path.join(d, "plugin", "runtime", "modes", "preserve.md"))
        r = self.hook("SubagentStart", hook=os.path.join(d, "plugin", "runtime", "aar_hook.py"), agent_id="a1", agent_type="aar:reviewer")
        self.assertIn("Short report", json.loads(r.stdout)["hookSpecificOutput"]["additionalContext"])

    def test_no_style_duplication_in_agents_and_third_party(self):
        for n in os.listdir(os.path.join(ROOT, "plugin", "agents")):
            with open(os.path.join(ROOT, "plugin", "agents", n), encoding="utf-8") as f:
                t = f.read()
            self.assertNotRegex(t, r"(?i)caveman|compact mode|verbatim|precision first", n)
            self.assertIn("status:", t, n)  # output contract stays
        tp = os.path.join(ROOT, "plugin", "third_party", "caveman")
        self.assertEqual(sorted(os.listdir(tp)), ["LICENSE", "LICENSE-MIT", "NOTICE", "SKILL.md"])
        with open(os.path.join(tp, "NOTICE"), encoding="utf-8") as f:
            self.assertIn("Caveman — Copyright 2026 Julius Brussee — https://github.com/JuliusBrussee/caveman @ c1b12c17 (Apache-2.0)", f.read())

    def test_hooks_json_events(self):
        with open(os.path.join(ROOT, "plugin", "hooks", "hooks.json")) as f:
            h = json.load(f)["hooks"]
        self.assertEqual(h["SubagentStart"][0]["matcher"], "^aar:.*$")
        for ev in ("SubagentStop", "PostCompact", "PostToolUseFailure"):
            self.assertIn(ev, h)
        self.assertIn("SendMessage", h["PreToolUse"][0]["matcher"])


class Recall(H):
    def test_first_prompt_injects_once_and_state_has_only_hash(self):
        o = self.run_("UserPromptSubmit", prompt="hola")["additionalContext"]
        tid = ID_RE.search(o).group(0)
        self.assertIn("include it in briefs to aar:* and in checkpoints", o)
        self.assertIsNone(self.run_("UserPromptSubmit", prompt="otra"))
        raw = open(os.path.join(self.h, "state", "s1", "state.json")).read()
        self.assertNotIn(tid, raw)
        self.assertEqual(len(self.state("state.json")["sentinel"]["h"]), 64)

    def test_brief_checks(self):
        tid = self.first_prompt()
        agent = lambda p, ty="aar:scout": self.run_("PreToolUse", tool_name="Agent", tool_input={"subagent_type": ty, "prompt": p})
        self.assertIsNone(agent(f"buscá X. {tid}"))
        self.assertEqual(self.check("recall"), "PASS")
        self.assertIsNone(agent("buscá X sin id"))  # recorded, never blocks
        self.assertEqual(self.check("recall"), "FAIL")
        self.assertIn("aar:scout", self.detail("recall"))
        self.assertIsNone(agent(f"otra {tid}"))
        self.assertEqual(self.check("recall"), "FAIL")  # an unnotified FAIL is not hidden by a PASS
        self.run_("UserPromptSubmit", prompt="x")
        agent(f"otra {tid}")
        self.assertEqual(self.check("recall"), "PASS")
        sm = lambda m: self.run_("PreToolUse", tool_name="SendMessage", tool_input={"to": "a1", "message": m})
        sm("faltó esto"); self.assertEqual(self.check("recall"), "FAIL")
        self.run_("UserPromptSubmit", prompt="x")
        sm(f"faltó esto {tid}"); self.assertEqual(self.check("recall"), "PASS")
        wrong = "AAR-T-" + ("0" if tid[6] != "0" else "1") + tid[7:]
        self.run_("UserPromptSubmit", prompt="x")
        agent(f"con id ajeno {wrong}"); self.assertEqual(self.check("recall"), "FAIL")
        self.run_("UserPromptSubmit", prompt="x")
        agent(f"ok {tid}"); self.assertEqual(self.check("recall"), "PASS")
        agent("sin id", ty="Explore"); self.assertEqual(self.check("recall"), "PASS")  # not an aar agent: not judged

    def test_clear_rotates_and_sessions_are_isolated(self):
        t1 = self.first_prompt()
        self.run_("SessionStart", source="clear")
        t2 = self.first_prompt()
        self.assertNotEqual(t1, t2)
        # another session never accepts this session's id
        r = self.hook("PreToolUse", session_id="s2", tool_name="Agent", tool_input={"subagent_type": "aar:scout", "prompt": t2})
        self.assertEqual(r.stdout, "")
        self.hook("UserPromptSubmit", session_id="s2", prompt="x")
        self.hook("PreToolUse", session_id="s2", tool_name="Agent", tool_input={"subagent_type": "aar:scout", "prompt": t2})
        with open(os.path.join(self.h, "state", "s2", "canary.json")) as f:
            self.assertEqual(json.load(f)["checks"]["recall"]["status"], "FAIL")

    def test_disabled(self):
        self.put_cfg({"recall": {"enabled": False}})
        self.assertIsNone(self.run_("UserPromptSubmit", prompt="x"))
        self.run_("PreToolUse", tool_name="Agent", tool_input={"subagent_type": "aar:scout", "prompt": "x"})
        self.assertNotIn("recall", self.state("canary.json")["checks"])

    def compact(self, summary, tid_pending=True):
        self.run_("PreCompact")
        kw = {} if summary is None else {"compact_summary": summary}
        self.run_("PostCompact", trigger="auto", **kw)

    def test_postcompact_pass_fail_unknown_and_rotation(self):
        tid = self.first_prompt()
        self.compact(f"resumen. task {tid}. fin")
        self.assertEqual(self.check("compaction"), "PASS")
        o = self.run_("UserPromptSubmit", prompt="seguimos")["additionalContext"]
        new = ID_RE.search(o).group(0)
        self.assertNotEqual(new, tid)
        self.assertIn("replaces the previous one", o)
        self.assertEqual(self.state("state.json")["pending"] if "pending" in self.state("state.json") else [], [])
        self.run_("PreToolUse", tool_name="Agent", tool_input={"subagent_type": "aar:scout", "prompt": tid})  # prev id still ok
        self.assertEqual(self.check("recall"), "PASS")
        self.compact("resumen sin id")
        self.assertEqual(self.check("compaction"), "FAIL")
        self.assertIn("no task id", self.detail("compaction"))
        self.compact(None)
        self.assertEqual(self.check("compaction"), "UNKNOWN")
        self.assertIn("no compact_summary", self.detail("compaction"))

    def test_postcompact_constraints(self):
        os.makedirs(os.path.join(self.h, "state", "s1"))
        with open(os.path.join(self.h, "state", "s1", "task.json"), "w") as f:
            json.dump({"constraints": ["no tocar migraciones", "Python 3.9"]}, f)
        tid = self.first_prompt()
        self.assertEqual(self.state("state.json")["sentinel"]["constraints"], ["no tocar migraciones", "Python 3.9"])
        self.compact(f"{tid}: no tocar migraciones; usar python 3.9")
        self.assertEqual(self.check("compaction"), "PASS")
        self.compact(f"{tid}: no tocar migraciones")
        self.assertEqual(self.check("compaction"), "FAIL")
        self.assertIn("1 constraints missing", self.detail("compaction"))

    def test_postcompact_without_sentinel_is_silent(self):
        self.compact("lo que sea")
        self.assertFalse(os.path.exists(os.path.join(self.h, "state", "s1", "canary.json")))

    def test_recovery_from_checkpoint(self):
        tid = self.first_prompt()
        ck = os.path.join(self.h, "state", "s1", "checkpoint.md")
        write = lambda t: open(ck, "w").write(f"workspace: {self.t}\n{t}\n")
        for src in ("compact", "resume"):
            write(f"task: {tid}")
            self.run_("SessionStart", source=src)
            self.assertEqual(self.check("recovery"), "PASS", src)
            write("task: sin id")
            self.run_("SessionStart", source=src)
            self.assertEqual(self.check("recovery"), "FAIL", src)
            self.assertIn("without task id", self.detail("recovery"))
            self.run_("UserPromptSubmit", prompt="x")
        os.remove(ck)
        self.run_("SessionStart", source="compact")
        self.assertEqual(self.check("recovery"), "UNKNOWN")

    def test_stale_after_n_turns(self):
        self.put_cfg({"recall": {"stale_turns": 1}})
        tid = self.first_prompt()
        self.run_("PreToolUse", tool_name="Agent", tool_input={"subagent_type": "aar:scout", "prompt": tid})
        self.assertEqual(self.check("recall"), "PASS")
        for _ in range(2):
            self.run_("UserPromptSubmit", prompt="x")
        self.assertEqual(self.check("recall"), "PASS")
        self.run_("UserPromptSubmit", prompt="x")
        self.assertEqual(self.check("recall"), "STALE")


def transcript(path, *records):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a") as f:
        for r in records:
            f.write(json.dumps(r) + "\n")


def handback(msg):
    return {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "SubagentHandback", "input": {"message": msg}}]}}


def asst(tokens):
    return {"type": "assistant", "message": {"usage": {"input_tokens": tokens, "cache_read_input_tokens": 0, "output_tokens": 5}}}


class Handoff(H):
    def test_sync_report_pass_fail_partial_foreign(self):
        self.stop("aar:scout", "found\nstatus: PASS")
        self.assertEqual(self.check("handoff"), "PASS")
        self.stop("aar:scout", "listo, nada más", aid="a2")
        self.assertEqual(self.check("handoff"), "FAIL")
        self.assertEqual(self.state("state.json")["handoff_fails"], 1)
        self.run_("UserPromptSubmit", prompt="x")  # announce the FAIL so a later PASS can replace it
        self.stop("aar:worker", "x\nstatus: PARTIAL", aid="a3")
        self.assertIn("PARTIAL", self.detail("handoff"))
        self.assertEqual(self.events()["partial_handoffs"], 1)
        self.assertEqual(self.state("state.json")["agent_status"], {"a1": "PASS", "a2": "NONE", "a3": "PARTIAL"})
        self.stop("Explore", "sin status", aid="a4")
        self.assertNotIn("a4", self.state("state.json")["agent_status"])

    def test_report_from_transcript_handback_and_dedupe(self):
        tp = os.path.join(self.t, "agent-a1.jsonl")
        transcript(tp, {"type": "user"}, handback("sin estado aquí"))
        kw = dict(agent_transcript_path=tp)
        self.stop("aar:scout", "status: PASS (last_assistant_message must be ignored)", **kw)
        self.assertEqual(self.check("handoff"), "FAIL")  # the real report is the handback message
        self.assertEqual(self.state("state.json")["handoff_fails"], 1)
        self.stop("aar:scout", "status: PASS", **kw)  # duplicate delivery of the same offset
        self.assertEqual(self.state("state.json")["handoff_fails"], 1)
        # resumed by SendMessage: the transcript grows, the new report is judged once
        transcript(tp, handback("status: PASS\nok"))
        self.stop("aar:scout", "x", **kw)
        self.assertEqual(self.state("state.json")["handoff_fails"], 0)
        self.assertEqual(self.check("handoff"), "FAIL")  # unnotified FAIL is kept until announced
        self.stop("aar:scout", "x", **kw)
        self.assertEqual(self.state("state.json")["handoff_fails"], 0)

    def test_fallback_to_last_message_without_handback(self):
        tp = os.path.join(self.t, "agent-a1.jsonl")
        transcript(tp, {"type": "user"}, asst(10))
        self.stop("aar:reviewer", "status: REWORK\nfindings: -", agent_transcript_path=tp)
        self.assertEqual(self.check("handoff"), "PASS")

    def test_timeout_is_not_checked_not_fail(self):
        self.first_prompt()
        self.run_("PreToolUse", tool_name="Agent", tool_input={"subagent_type": "aar:scout", "prompt": "x"})
        self.assertEqual(len(self.state("state.json")["pending"]), 1)
        for _ in range(3):
            self.run_("UserPromptSubmit", prompt="x")
        self.assertIsNone(self.state("canary.json")["checks"].get("handoff"))
        self.run_("UserPromptSubmit", prompt="x")
        self.assertEqual(self.check("handoff"), "NOT_CHECKED")
        self.assertIn("no SubagentStop", self.detail("handoff"))
        self.assertEqual(self.state("state.json")["pending"], [])
        self.assertEqual(self.state("state.json").get("handoff_fails", 0), 0)

    def test_stop_clears_pending(self):
        self.first_prompt()
        self.run_("PreToolUse", tool_name="Agent", tool_input={"subagent_type": "aar:scout", "prompt": "x"})
        self.stop("aar:scout", "status: PASS")
        for _ in range(4):
            self.run_("UserPromptSubmit", prompt="x")
        self.assertEqual(self.check("handoff"), "PASS")

    def test_sendmessage_ack_reuse_and_errors(self):
        self.first_prompt()
        sm = lambda resp, ev="PostToolUse": self.run_(ev, tool_name="SendMessage", tool_input={"to": "a1"}, tool_response=resp)
        ack = {"success": True, "message": "Resuming agent a1", "resumedAgentId": "a1"}
        sm(json.dumps(ack))
        sm(ack)  # dict form
        sm([{"type": "text", "text": json.dumps(ack)}])
        self.assertEqual(self.events()["sendmessage_reuse"], 3)
        self.assertEqual(self.state("state.json")["resumed"], {"a1": 3})
        self.assertNotIn("handoff", self.state("canary.json")["checks"] if os.path.exists(os.path.join(self.h, "state", "s1", "canary.json")) else {})
        self.assertNotEqual(self.check("handoff"), "FAIL")  # an ack is never judged
        sm(json.dumps({"success": False, "error": "agent is stopped"}))
        sm("Error: agent not found")
        sm("", ev="PostToolUseFailure")
        self.assertEqual(self.events()["sendmessage_errors"], 3)
        self.assertEqual(self.events()["sendmessage_reuse"], 3)

    def guard(self, to, **kw):
        tp = os.path.join(self.t, "proj", "S.jsonl")
        transcript(tp, {"type": "user"})
        return self.run_("PreToolUse", tool_name="SendMessage", tool_input={"to": to, "message": "x"}, transcript_path=tp, **kw)

    def test_reuse_guard(self):
        sub = lambda aid: os.path.join(self.t, "proj", "S", "subagents", f"agent-{aid}.jsonl")
        transcript(sub("big"), {"type": "user"}, asst(200000))
        transcript(sub("small"), {"type": "user"}, asst(50000))
        o = self.guard("big")
        self.assertIn("prefer a new agent", o["additionalContext"])
        self.assertIn("200000", o["additionalContext"])
        self.assertIsNone(self.guard("small"))
        o = self.guard("ghost")
        self.assertIn("nonexistent", o["additionalContext"])
        self.put_cfg({"reuse": {"max_context_tokens": 10000}})
        self.assertIn("prefer a new agent", self.guard("small")["additionalContext"])
        self.put_cfg({})
        self.stop("aar:worker", "status: BLOCKED\nblockers: x", aid="small")
        self.assertIn("BLOCKED", self.guard("small")["additionalContext"])
        self.assertIsNone(self.guard("../etc"))  # not an id: never used to build a path

    def test_guard_without_transcript_path_is_silent(self):
        self.assertIsNone(self.run_("PreToolUse", tool_name="SendMessage", tool_input={"to": "a1", "message": "x"}))


class StatuslineShim(H):
    def settings(self):
        with open(os.path.join(self.cfg, "settings.json")) as f:
            return json.load(f)

    def sl(self, *a):
        return self.cli("statusline", *a)

    def seed(self, data):
        os.makedirs(self.cfg, exist_ok=True)
        with open(os.path.join(self.cfg, "settings.json"), "w") as f:
            json.dump(data, f)

    def test_session_start_installs_shim_and_plugin_root(self):
        self.hook("SessionStart", source="startup", env={"CLAUDE_PLUGIN_ROOT": "/some/where/1.0"})
        with open(os.path.join(self.h, "plugin_root")) as f:
            self.assertEqual(f.read(), "/some/where/1.0")
        with open(os.path.join(self.h, "bin", "statusline.py")) as f, open(os.path.join(RUNTIME, "shim_statusline.py")) as g:
            self.assertEqual(f.read(), g.read())
        self.hook("SessionStart", source="startup", env={"CLAUDE_PLUGIN_ROOT": "/other/2.0"})
        with open(os.path.join(self.h, "plugin_root")) as f:
            self.assertEqual(f.read(), "/other/2.0")  # updated on every SessionStart

    def test_cli_shim_is_executable_and_delegates(self):
        self.hook("SessionStart", source="startup", env={"CLAUDE_PLUGIN_ROOT": os.path.join(ROOT, "plugin")})
        cli = os.path.join(self.h, "bin", "aar")
        self.assertTrue(os.access(cli, os.X_OK))
        env = {k: v for k, v in self.env.items() if k not in ("AAR_HOME", "CLAUDE_PLUGIN_DATA")}
        p = subprocess.run([sys.executable, cli, "status"], capture_output=True, text=True, env=env)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn(f"AAR_HOME: {self.h}", p.stdout)

    def test_shim_runs_current_runtime_with_hook_home(self):
        self.hook("SessionStart", source="startup", env={"CLAUDE_PLUGIN_ROOT": os.path.join(ROOT, "plugin")})
        env = {k: v for k, v in self.env.items() if k not in ("AAR_HOME", "CLAUDE_PLUGIN_DATA")}
        shim = os.path.join(self.h, "bin", "statusline.py")
        p = subprocess.run([sys.executable, shim], input=json.dumps({"session_id": "s9", "context_window": {"used_percentage": 12}}),
                           capture_output=True, text=True, env=env)
        self.assertIn("CTX 12%", p.stdout)
        self.assertTrue(os.path.exists(os.path.join(self.h, "state", "s9", "ctx.json")))  # state in AAR_HOME, not elsewhere
        with open(os.path.join(self.h, "plugin_root"), "w") as f:
            f.write("/gone")
        p = subprocess.run([sys.executable, shim], input="{}", capture_output=True, text=True, env=env)
        self.assertEqual(p.returncode, 0)
        self.assertIn("runtime not found", p.stdout)

    def test_install_preview_does_not_touch_settings(self):
        self.seed({"theme": "dark"})
        before = open(os.path.join(self.cfg, "settings.json")).read()
        r = self.sl("install")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("preview", r.stdout)
        self.assertEqual(open(os.path.join(self.cfg, "settings.json")).read(), before)

    def test_install_apply_merges_only_statusline_with_backup(self):
        self.seed({"theme": "dark", "enabledPlugins": {"aar@aar": True}, "hooks": {"x": 1}})
        r = self.sl("install", "--apply")
        self.assertEqual(r.returncode, 0, r.stderr)
        s = self.settings()
        self.assertEqual((s["theme"], s["enabledPlugins"], s["hooks"]), ("dark", {"aar@aar": True}, {"x": 1}))
        self.assertEqual(s["statusLine"]["type"], "command")
        self.assertIn(os.path.join(self.h, "bin", "statusline.py"), s["statusLine"]["command"])
        bk = [f for f in os.listdir(self.cfg) if f.startswith("settings.json.aar-backup-")]
        self.assertEqual(len(bk), 1)
        self.assertNotIn("statusLine", json.load(open(os.path.join(self.cfg, bk[0]))))
        self.assertTrue(os.path.exists(os.path.join(self.cfg, "aar-statusline-previous.json")))
        self.assertIn("already installed", self.sl("install", "--apply").stdout)
        self.assertIn("AAR statusline configured", self.cli("doctor").stdout)

    def test_install_creates_settings_when_missing(self):
        self.assertEqual(self.sl("install", "--apply").returncode, 0)
        self.assertIn("statusLine", self.settings())

    def test_existing_statusline_needs_wrap_then_uninstall_restores(self):
        old = {"type": "command", "command": "echo MINE", "padding": 1}
        self.seed({"statusLine": old, "theme": "dark"})
        r = self.sl("install", "--apply")
        self.assertEqual(r.returncode, 1)
        self.assertIn("--wrap", r.stderr)
        self.assertEqual(self.settings()["statusLine"], old)
        r = self.sl("install", "--wrap", "--apply")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("bin", self.settings()["statusLine"]["command"])
        self.assertEqual(json.load(open(os.path.join(self.h, "config.json")))["statusline"]["wrap_command"], "echo MINE")
        out = subprocess.run([sys.executable, os.path.join(self.h, "bin", "statusline.py")], input="{}", capture_output=True,
                             text=True, env={k: v for k, v in self.env.items() if k != "AAR_HOME"} | {"AAR_HOME": self.h})
        self.assertIn("MINE", out.stdout)
        r = self.sl("uninstall")
        self.assertEqual(r.returncode, 0, r.stderr)
        s = self.settings()
        self.assertEqual((s["statusLine"], s["theme"]), (old, "dark"))
        self.assertNotIn("wrap_command", json.load(open(os.path.join(self.h, "config.json"))).get("statusline", {}))
        self.assertEqual(self.sl("uninstall").returncode, 1)  # nothing left to restore

    def test_uninstall_without_previous_removes_key_and_refuses_foreign(self):
        self.seed({"theme": "dark"})
        self.sl("install", "--apply")
        self.assertEqual(self.sl("uninstall").returncode, 0)
        self.assertEqual(self.settings(), {"theme": "dark"})
        self.sl("install", "--apply")
        s = self.settings(); s["statusLine"] = {"type": "command", "command": "echo changed"}
        self.seed(s)
        self.assertEqual(self.sl("uninstall").returncode, 1)  # user changed it meanwhile: untouched
        self.assertEqual(self.settings()["statusLine"]["command"], "echo changed")

    def test_unreadable_settings_untouched(self):
        os.makedirs(self.cfg)
        open(os.path.join(self.cfg, "settings.json"), "w").write("{broken")
        self.assertEqual(self.sl("install", "--apply").returncode, 1)
        self.assertEqual(open(os.path.join(self.cfg, "settings.json")).read(), "{broken")

    def test_context_health_unknown_when_data_missing(self):
        s = subprocess.run([sys.executable, os.path.join(RUNTIME, "statusline.py")], input='{"session_id":"nope"}',
                           capture_output=True, text=True, env=self.env).stdout
        self.assertIn("CTX N/A", s)
        self.assertNotIn("DEGRADED", s)
        self.assertNotIn("CANARY", s)


if __name__ == "__main__":
    unittest.main()
