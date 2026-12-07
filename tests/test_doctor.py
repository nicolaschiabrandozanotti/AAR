"""aar doctor context / cache and the metrics additions. Synthetic data only; never touches the real ~/.claude."""
import json, os, shutil, sys, tempfile, unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "plugin", "runtime"))
import doctor as D
import metrics as M


def wj(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f)


def wt(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def req(i, ts, model="claude-opus-5-5", inp=10, cr=0, w5=0, w1=0, out=5, think=0, effort=None, **extra):
    u = {"input_tokens": inp, "output_tokens": out, "cache_read_input_tokens": cr, "cache_creation_input_tokens": w5 + w1,
         "cache_creation": {"ephemeral_5m_input_tokens": w5, "ephemeral_1h_input_tokens": w1}}
    if think:
        u["output_tokens_details"] = {"thinking_tokens": think}
    d = {"type": "assistant", "timestamp": ts, "message": {"id": "m%s" % i, "model": model, "usage": u}}
    if effort:
        d["effort"] = effort
    d.update(extra)
    return d


def ts(m):  # minutes after a fixed midnight
    return "2026-01-01T%02d:%02d:00Z" % (m // 60, m % 60)


class Frontmatter(unittest.TestCase):
    def fm(self, body):
        return D.parse_frontmatter("---\n" + body + "\n---\nbody")

    def test_forms(self):
        self.assertEqual(self.fm("description: plain text here")["description"], "plain text here")
        self.assertEqual(self.fm("description: 'it''s quoted'")["description"], "it's quoted")
        self.assertEqual(self.fm('description: "dq \\"x\\""')["description"], 'dq "x"')
        self.assertEqual(self.fm("description: >\n  folded\n  text\nname: n")["description"], "folded text")
        self.assertEqual(self.fm("description: >-\n  a\n  b\nwhen_to_use: w")["description"], "a b")
        self.assertEqual(self.fm("description: |\n  l1\n  l2\nx: y")["description"], "l1\nl2")
        self.assertEqual(self.fm("description: plain\n  continued\nname: n")["description"], "plain continued")

    def test_unicode_and_when_to_use(self):
        f = self.fm("description: ñandú ✓\nwhen_to_use: |\n  cuándo\ndisable-model-invocation: true")
        self.assertEqual(f["description"], "ñandú ✓")
        self.assertEqual(f["when_to_use"], "cuándo")
        self.assertEqual(f["disable-model-invocation"], "true")

    def test_no_or_broken_frontmatter(self):
        self.assertEqual(D.parse_frontmatter("no front matter"), {})
        self.assertEqual(D.parse_frontmatter("---\ndescription: x\n"), {})  # unterminated
        self.assertEqual(D.parse_frontmatter(""), {})


class Ctx(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.cfg, self.cwd = self.d + "/cfg", self.d + "/work"
        os.makedirs(self.cwd)
        self.env = {k: os.environ.get(k) for k in ("CLAUDE_CONFIG_DIR", "AAR_PROJECTS", "ENABLE_TOOL_SEARCH", "HOME")}
        os.environ["CLAUDE_CONFIG_DIR"] = self.cfg
        os.environ.pop("AAR_PROJECTS", None)
        os.environ["ENABLE_TOOL_SEARCH"] = "auto"
        self.addCleanup(self.restore)
        wt(self.cfg + "/CLAUDE.md", "global rule " + "x" * 80 + "\n@extra.md\n")
        wt(self.cfg + "/extra.md", "e" * 400)
        wt(self.cwd + "/CLAUDE.md", "project\nglobal rule " + "x" * 80 + "\n")
        slug = D.slug(self.cwd)
        wt(self.cfg + "/projects/%s/memory/MEMORY.md" % slug, "m" * 100)
        # plugin with 2 skills (one disabled-model, one long block description), 1 agent
        pi = self.d + "/plug"
        wt(pi + "/skills/a/SKILL.md", "---\nname: a\ndescription: >\n  " + "word " * 600 + "\n---\nb")
        wt(pi + "/skills/b/SKILL.md", "---\nname: b\ndescription: short\ndisable-model-invocation: true\n---\nb")
        wt(pi + "/agents/ag.md", "---\nname: ag\ndescription: agent d\n---\n")
        wt(pi + "/plugin.json", "{}")
        wj(self.cfg + "/plugins/installed_plugins.json", {"version": 2, "plugins": {
            "p1@m": [{"installPath": pi}], "p2@m": [{"installPath": self.d + "/missing"}], "off@m": [{"installPath": pi}]}})
        wj(self.cfg + "/settings.json", {"enabledPlugins": {"p1@m": True, "p2@m": True, "off@m": False}, "skillOverrides": {"us": "off"}})
        wj(self.cwd + "/.claude/settings.json", {"enabledPlugins": {"p2@m": False}})
        wt(self.cfg + "/skills/us/SKILL.md", "---\nname: us\ndescription: user skill\n---\n")
        wj(self.cfg + "/.claude.json", {"mcpServers": {"srv1": {"command": "SECRETCMD", "env": {"K": "SECRETENV"}}},
                                        "projects": {self.cwd: {"mcpServers": {"srv2": {"url": "https://SECRET.example/x"}}}}})
        wj(self.cwd + "/.mcp.json", {"mcpServers": {"srv3": {"command": "SECRETCMD2"}}})

    def restore(self):
        for k, v in self.env.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)

    def test_report(self):
        r = D.context_report(self.cwd, 14)
        files = {os.path.basename(f["path"]): f for f in r["claude_md"]}
        self.assertIn("CLAUDE.md", files)
        self.assertEqual(r["memory"]["bytes"], 100)
        g = [f for f in r["claude_md"] if f["path"].startswith(self.cfg)][0]
        self.assertEqual(g["imports"][0]["bytes"], 400)
        self.assertGreater(g["bytes"], 400)
        self.assertEqual(g["tokens_est"], g["bytes"] // 4)
        pl = {p["name"]: p for p in r["plugins"]}
        self.assertEqual(set(pl), {"p1@m"})  # p2 disabled by the project, off disabled by the user
        p = pl["p1@m"]
        self.assertEqual((p["skills"], p["agents"], p["commands"], p["disable_model_invocation"]), (2, 1, 0, 1))
        self.assertEqual(p["description_chars"], 1536 + len("short") + len("agent d"))  # skill capped at 1536; agent description added
        self.assertEqual(r["user_skills"]["count"], 1)
        self.assertEqual(r["skill_overrides"], {"us": "off"})
        self.assertEqual(r["mcp"]["servers"], ["srv1", "srv2", "srv3"])
        self.assertEqual(r["mcp"]["enable_tool_search"], "auto")
        self.assertEqual(r["duplicates"]["count"], 1)
        self.assertGreater(r["aar"]["policy_bytes"], 0)
        self.assertIn("rg", r["tools"])

    def test_privacy(self):
        r = D.context_report(self.cwd, 14)
        out = json.dumps(r) + D.fmt_context(r)
        for s in ("SECRETCMD", "SECRETENV", "SECRET.example", "global rule"):
            self.assertNotIn(s, out)

    def test_missing_everything(self):
        os.environ["CLAUDE_CONFIG_DIR"] = self.d + "/nothing"
        r = D.context_report(self.d + "/nowhere", 14)
        self.assertEqual(r["claude_md"], [])
        self.assertEqual(r["plugins"], [])
        self.assertIsNone(r["observed_startup"])
        D.fmt_context(r)

    def test_observed_and_pruning(self):
        pd = self.cfg + "/projects/" + D.slug(self.cwd)
        side = req(0, ts(0), inp=1, isSidechain=True)
        rows = [side, req(1, ts(1), inp=5, cr=100, w1=900), req(2, ts(2), inp=1)]
        rows.insert(1, {"type": "user", "message": {"role": "user", "content": [{"type": "text", "text": "hi"}]}})
        rows += [{"type": "assistant", "timestamp": ts(3), "message": {"id": "t1", "model": "x", "usage": {"input_tokens": 1}, "content": [
            {"type": "tool_use", "name": "Skill", "input": {"skill": "p1:a"}}, {"type": "tool_use", "name": "mcp__srv1__go", "input": {}}]}}]
        wt(pd + "/s1.jsonl", "\n".join(json.dumps(x) for x in rows) + "\nnot json\n")
        r = D.context_report(self.cwd, 14)
        self.assertEqual(r["observed_startup"]["tokens"], 1005)
        pr = r["pruning"]
        self.assertEqual(pr["transcripts"], 1)
        self.assertIn("srv2", pr["mcp_never_called"])
        self.assertNotIn("srv1", pr["mcp_never_called"])
        self.assertEqual(pr["plugins_never_used"], [])
        self.assertFalse(pr["sample_sufficient"])
        self.assertEqual(pr["suggestions"], [])  # < 5 sessions: no suggestions
        self.assertIn("insufficient sample (1 sessions) [INFERRED]", D.fmt_context(r))
        os.utime(pd + "/s1.jsonl", (1, 1))  # outside the window
        self.assertEqual(D.context_report(self.cwd, 14)["pruning"]["transcripts"], 0)


class Prune(Ctx):
    def test_enough_sessions_and_opaque_plugins(self):
        pd = self.cfg + "/projects/" + D.slug(self.cwd)
        for i in range(5):
            wt(pd + "/s%d.jsonl" % i, json.dumps(req(i, ts(i))) + "\n")
        wj(self.d + "/plug2/hooks/hooks.json", {})
        wt(self.d + "/plug2/skills/z/SKILL.md", "---\nname: z\ndescription: d\n---\n")
        inst = json.load(open(self.cfg + "/plugins/installed_plugins.json"))
        inst["plugins"]["hk@m"] = [{"installPath": self.d + "/plug2"}]
        wj(self.cfg + "/plugins/installed_plugins.json", inst)
        wj(self.cfg + "/settings.json", {"enabledPlugins": {"p1@m": True, "hk@m": True}})
        pr = D.context_report(self.cwd, 14)["pruning"]
        self.assertTrue(pr["sample_sufficient"])
        self.assertEqual(pr["plugins_never_used"], ["p1@m"])
        self.assertEqual(pr["usage_not_observable"], ["hk@m"])
        self.assertTrue(any("p1@m" in x for x in pr["suggestions"]))
        self.assertFalse(any("hk@m" in x for x in pr["suggestions"]))
        self.assertIn("usage not observable from transcripts (hooks/MCP): hk@m", D.fmt_context(D.context_report(self.cwd, 14)))

    def test_insufficient_lists_without_suggestions(self):
        pd = self.cfg + "/projects/" + D.slug(self.cwd)
        wt(pd + "/s1.jsonl", json.dumps(req(1, ts(0))) + "\n")
        pr = D.context_report(self.cwd, 14)["pruning"]
        self.assertEqual(pr["plugins_never_used"], ["p1@m"])
        self.assertEqual(pr["suggestions"], [])


class Cache(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        os.environ["AAR_PROJECTS"] = self.d + "/p"
        self.addCleanup(os.environ.pop, "AAR_PROJECTS", None)

    def sess(self, rows, agents=None, sid="S1"):
        base = self.d + "/p/proj/" + sid
        wt(base + ".jsonl", "\n".join(json.dumps(x) for x in rows) + "\nBROKEN{\n")
        for n, ar in (agents or {}).items():
            wt(base + "/subagents/agent-%s.jsonl" % n, "\n".join(json.dumps(x) for x in ar) + "\n")
        return D.cache_report(sid)

    def cause(self, rows):
        r = self.sess(rows)
        self.assertEqual(len(r["rebuilds"]), 1, r["rebuilds"])
        return r["rebuilds"][0]["cause"]

    def test_thread_stats(self):
        r = self.sess([req(1, ts(0), w1=3000, think=7, effort="high"), req(2, ts(1), cr=3000, inp=1000, effort="low", out=9)])
        t = r["threads"][0]
        self.assertEqual((t["requests"], t["cache_read"], t["cache_write_1h"], t["cache_write_5m"], t["thinking_tokens"]), (2, 3000, 3000, 0, 7))
        self.assertEqual(t["hit_ratio"], round(3000 / (3010 + 4000), 4))
        self.assertEqual(t["efforts"], ["high", "low"])
        self.assertEqual(t["models"], ["claude-opus-5-5"])
        self.assertEqual(r["rebuilds"], [])
        self.assertEqual(r["labels"]["rebuild.cause"], "INFERRED")

    def test_cause_compaction(self):
        rows = [req(1, ts(0), w1=5000), {"type": "system", "subtype": "compact_boundary", "timestamp": ts(1)}, req(2, ts(1), w1=5000)]
        self.assertEqual(self.cause(rows), "compaction")
        rows[1] = {"type": "user", "isCompactSummary": True, "timestamp": ts(1), "message": {"content": "x"}}
        self.assertEqual(self.cause(rows), "compaction")

    def test_cause_model(self):
        self.assertEqual(self.cause([req(1, ts(0), w1=5000), req(2, ts(1), model="claude-sonnet-5-5", w1=5000)]), "model change")

    def test_cause_ttl(self):
        self.assertEqual(self.cause([req(1, ts(0), w1=5000), req(2, ts(61), w1=5000)]), "idle gap > TTL")
        self.assertEqual(self.cause([req(1, ts(0), w5=5000), req(2, ts(6), w5=5000)]), "idle gap > TTL")
        # exactly within TTL is not an expiry
        self.assertEqual(self.cause([req(1, ts(0), w5=5000), req(2, ts(5), w5=5000)]), "unknown (system prompt / tool list change?)")

    def test_cause_effort(self):
        old = "claude-opus-4-6"
        self.assertEqual(self.cause([req(1, ts(0), model=old, w1=5000, effort="low"), req(2, ts(1), model=old, w1=5000, effort="high")]), "effort change")
        self.assertEqual(self.cause([req(1, ts(0), w1=5000, effort="low"), req(2, ts(1), w1=5000, effort="high")]), "unknown (system prompt / tool list change?)")

    def test_rebuild_thresholds(self):
        self.assertEqual(self.sess([req(1, ts(0), w1=5000), req(2, ts(1), w1=1500, cr=100)])["rebuilds"], [])  # < 2000
        self.assertEqual(self.sess([req(1, ts(0), w1=5000), req(2, ts(1), w1=2500, cr=3000)])["rebuilds"], [])  # < 50%
        self.assertEqual(len(self.sess([req(1, ts(0), w1=5000), req(2, ts(1), w1=2500, cr=2400)])["rebuilds"]), 1)

    def test_growth_write_is_not_a_rebuild(self):
        r = self.sess([req(1, ts(0), w5=9000), req(2, ts(1), cr=9000, w5=9000), req(3, ts(2), cr=18000, w5=3000)])
        self.assertEqual(r["rebuilds"], [])

    def test_subagents(self):
        ag = {"a": [req(1, ts(0), w5=4000)],
              "b": [req(1, ts(0), w5=4000), req(2, ts(1), cr=4000), req(3, ts(20), cr=100, w5=4000)]}
        r = self.sess([req(1, ts(0), w1=3000)], ag)
        sf = r["subagents"]
        self.assertEqual(sf["cold_start"], ["a"])
        self.assertEqual(sf["reuse_after_expiry"], 1)
        names = {t["thread"] for t in r["threads"]}
        self.assertEqual(names, {"main", "agent-a", "agent-b"})
        self.assertTrue(any("subagentPromptCacheTtl" in x for x in r["recommendations"]))
        self.assertTrue(all("ESTIMATE" in x or "may" in x or "if" in x for x in r["recommendations"]))

    def test_dedupe_by_message_id_and_missing(self):
        r = self.sess([req(1, ts(0), w1=3000, out=1), req(1, ts(0), w1=3000, out=2)])
        self.assertEqual(r["threads"][0]["requests"], 1)
        self.assertIsNone(D.cache_report("nope"))

    def test_main_cli_and_json(self):
        self.sess([req(1, ts(0), w1=3000)])
        import io, contextlib
        b = io.StringIO()
        with contextlib.redirect_stdout(b):
            self.assertEqual(D.main(["cache", "--session", "S1", "--json"]), 0)
        j = json.loads(b.getvalue())
        self.assertEqual(set(j), {"session", "threads", "rebuilds", "subagents", "recommendations", "labels"})
        b = io.StringIO()
        os.environ["CLAUDE_CODE_SESSION_ID"] = "S1"
        self.addCleanup(os.environ.pop, "CLAUDE_CODE_SESSION_ID", None)
        with contextlib.redirect_stdout(b):
            self.assertEqual(D.main(["cache", "--last-session"]), 0)
        self.assertIn("[DERIVED]", b.getvalue())


class MetricsAdd(unittest.TestCase):
    def test_new_fields(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        os.environ["AAR_PROJECTS"] = d + "/p"; os.environ["AAR_HOME"] = d + "/rt"
        self.addCleanup(os.environ.pop, "AAR_PROJECTS", None); self.addCleanup(os.environ.pop, "AAR_HOME", None)
        rows = [req(1, ts(0), w1=100, w5=50, think=7, effort="high"), req(2, ts(1), w5=10, think=3, effort="low")]
        wt(d + "/p/proj/S1.jsonl", "\n".join(json.dumps(x) for x in rows) + "\n")
        wj(d + "/rt/state/S1/events.json", {"loop_repeats": 2, "dup_reads": 1})
        wj(d + "/rt/state/S1/ctx.json", {"rate_limits": {"five_hour": {"used_percentage": 12}}})
        s = M.analyze(d + "/p/proj/S1.jsonl")
        r = M.aggregate([s])
        m = r["models"]["claude-opus-5-5"]
        self.assertEqual((m["thinking_tokens"], m["cache_write_1h"], m["cache_write_5m"]), (10, 100, 60))
        self.assertEqual(m["efforts"], ["high", "low"])
        ps = r["per_session"][0]
        self.assertEqual(ps["loop_guard"]["loop_repeats"], 2)
        self.assertEqual(ps["loop_guard"]["output_filter_applied"], "N/A")
        self.assertEqual(ps["rate_limits"]["five_hour"], {"used_percentage": 12})
        self.assertEqual(ps["rate_limits"]["seven_day"], "N/A")
        for k in ("in", "out", "cache_read", "cache_write", "cost_usd", "price"):  # old keys stay
            self.assertIn(k, m)
        self.assertIn("thinking", M.fmt(r, "models"))

def startup_rows(shape=True, snapshot=False):
    att = lambda t, **k: {"type": "attachment", "attachment": dict(type=t, **k)}
    rows = [att("hook_additional_context", hookEvent="SessionStart", content=["h" * 400, "u" * 80], hookKinds=["PluginHookText foo@m", "PluginHookText unknown"]),
            att("skill_listing", content="- foo:one: " + "d" * 100 + "\n  continued line\n- plain: " + "e" * 50 + "\n- foo:two: x"),
            att("agent_listing_delta", addedLines=["- foo:ag: " + "a" * 60, "- gp: b"]),
            att("mcp_instructions_delta", addedNames=["srvA"], addedBlocks=["i" * 200]),
            att("deferred_tools_delta", addedLines=["t1", "t2"]),
            att("instructions", files=[{"path": "/x/CLAUDE.md", "type": "User", "content": "c" * 120}]),
            att("session_context", context={"k": "v" * 10}),
            {"type": "user", "message": {"role": "user", "content": "p" * 40}}]
    if shape:
        rows.append({"type": "api-request-shape", "shape": {"system": [{"type": "text", "text": "s" * 100}],
                     "tools": [{"name": "Bash", "description": "x" * 50}, {"name": "mcp__srvA__t1", "description": "y"}, {"name": "mcp__srvA__t2", "description": "z"}]}})
    if snapshot:
        rows.append(att("prompt_snapshot", systemPrompt=["q" * 60, "r" * 40]))
    rows.append(req(1, ts(0), inp=3, cr=100, w5=50))
    return rows


class Startup(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.env = {k: os.environ.get(k) for k in ("CLAUDE_CONFIG_DIR", "AAR_PROJECTS")}
        os.environ["CLAUDE_CONFIG_DIR"] = self.d + "/cfg"
        os.environ.pop("AAR_PROJECTS", None)
        self.addCleanup(lambda: [os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v) for k, v in self.env.items()])

    def run_(self, rows, sid="SID1"):
        cwd = self.d + "/w"
        p = os.path.join(self.d, "cfg", "projects", D.slug(cwd), sid + ".jsonl")
        wt(p, "\n".join(json.dumps(x) for x in rows) + "\nBROKEN{\n")
        return D.startup_report(p, cwd), cwd

    def test_components_and_unattributed(self):
        r, _ = self.run_(startup_rows())
        c = {k: v["chars"] for k, v in r["components"].items()}
        self.assertEqual(c["system prompt"], 100)
        self.assertEqual(c["MCP instructions"], 200)
        self.assertEqual(c["deferred tool names"], 6)
        self.assertEqual(c["CLAUDE.md instructions"], 120)
        self.assertEqual(c["initial user prompt(s)"], 40)
        self.assertEqual(c["SessionStart/other hook context"], 480)
        self.assertEqual(r["measured_tokens"], 153)
        self.assertEqual(r["estimated_tokens"], sum(v for v in c.values() if v) // 4)
        self.assertEqual(r["unattributed_tokens"], 153 - r["estimated_tokens"])
        self.assertEqual(r["hooks"], {"foo@m": 400, "unidentified hook": 80})
        self.assertEqual(sorted(r["skills_by_prefix"]), ["(no plugin prefix: user/built-in)", "foo"])
        self.assertGreater(r["skills_by_prefix"]["foo"], 110)
        self.assertEqual(r["agents_by_prefix"]["foo"], len("- foo:ag: " + "a" * 60) + 1)
        self.assertEqual(r["mcp_tools_by_server"].keys(), {"srvA"})
        self.assertEqual([n for n, _ in r["tools"] if n == "Bash"], ["Bash"])

    def test_output_has_names_and_sizes_only(self):
        r, _ = self.run_(startup_rows())
        out = D.fmt_startup(r)
        for secret in ("d" * 20, "h" * 20, "c" * 20, "x" * 20, "p" * 20):
            self.assertNotIn(secret, out)
        self.assertIn("unattributed = measured - sum(estimates)", out)
        self.assertIn("MCP srvA: 2 tools", out)
        self.assertIn("UNVERIFIED", out)
        self.assertIn("[ESTIMATE", out)

    def test_no_hook_context_rows_does_not_crash(self):
        rows = [x for x in startup_rows() if (x.get("attachment") or {}).get("type") not in ("hook_additional_context", "hook_success")]
        r, _ = self.run_(rows)
        D.fmt_startup(r)  # renders without raising
        self.assertEqual(r["components"]["system prompt"]["chars"], 100)

    def test_missing_shape_falls_back_then_na(self):
        r, _ = self.run_(startup_rows(shape=False, snapshot=True))
        self.assertEqual((r["components"]["system prompt"]["chars"], r["system_source"]), (100, "prompt_snapshot"))
        self.assertIsNone(r["components"]["tool schemas (eager)"]["chars"])
        r, _ = self.run_(startup_rows(shape=False))
        self.assertIsNone(r["components"]["system prompt"]["chars"])
        self.assertIn("N/A", D.fmt_startup(r))

    def test_no_assistant_means_na_total(self):
        r, _ = self.run_(startup_rows()[:-1])
        self.assertIsNone(r["measured_tokens"])
        self.assertIsNone(r["unattributed_tokens"])

    def test_opportunities_ranked_with_levers(self):
        os.makedirs(self.d + "/w", exist_ok=True)
        wj(self.d + "/cfg/settings.json", {"enabledPlugins": {"foo@m": True}})
        r, _ = self.run_(startup_rows())
        t = [o["tokens_est"] for o in r["opportunities"]]
        self.assertEqual(t, sorted(t, reverse=True))
        levers = " | ".join(o["lever"] for o in r["opportunities"])
        self.assertIn('enabledPlugins {"foo@m": false}', levers)
        self.assertIn("UNVERIFIED", levers)

    def test_cli(self):
        rows = startup_rows()
        cwd = self.d + "/w"
        wt(os.path.join(self.d, "cfg", "projects", D.slug(cwd), "SIDX.jsonl"), "\n".join(json.dumps(x) for x in rows) + "\n")
        import io, contextlib
        b = io.StringIO()
        with contextlib.redirect_stdout(b):
            rc = D.main(["context", "--startup", "--cwd", cwd, "--session", "SIDX"])
        self.assertEqual(rc, 0)
        self.assertIn("measured total (first assistant usage): 153", b.getvalue())
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(D.main(["context", "--startup", "--cwd", cwd, "--session", "NOPE"]), 1)


class Detect(Ctx):
    def fake_bin(self, name, out):
        b = self.d + "/bin"
        wt(b + "/" + name, "#!/bin/sh\necho '%s'\n" % out)
        os.chmod(b + "/" + name, 0o755)
        return b

    def test_sg_is_not_ast_grep(self):
        b = self.fake_bin("sg", "sg (util-linux 2.40)")
        self.fake_bin("ast-grep", "ast-grep 0.30.0")
        old = os.environ["PATH"]
        os.environ["PATH"] = b + os.pathsep + old
        self.addCleanup(os.environ.__setitem__, "PATH", old)
        self.assertFalse(D.is_ast_grep("sg"))
        self.assertTrue(D.is_ast_grep("ast-grep"))
        self.assertFalse(D.is_ast_grep("definitely-not-installed-xyz"))
        t = D.context_report(self.cwd, 14)["tools"]
        self.assertEqual((t["sg"], t["ast-grep"]), (False, True))

    def test_has_hooks_variants(self):
        base = self.d + "/hk"
        self.assertFalse(D.has_hooks(base))
        wj(base + "/hooks/other.json", {})
        self.assertTrue(D.has_hooks(base))
        wj(self.d + "/hk2/plugin.json", {"hooks": {}})
        self.assertTrue(D.has_hooks(self.d + "/hk2"))
        wj(self.d + "/hk3/.claude-plugin/plugin.json", {"hooks": "x"})
        self.assertTrue(D.has_hooks(self.d + "/hk3"))
        wj(self.d + "/hk4/plugin.json", {"name": "n"})
        self.assertFalse(D.has_hooks(self.d + "/hk4"))

    def test_plugin_with_hooks_json_is_not_observable_not_unused(self):
        pd = self.cfg + "/projects/" + D.slug(self.cwd)
        for i in range(5):
            wt(pd + "/s%d.jsonl" % i, json.dumps(req(i, ts(i))) + "\n")
        wj(self.d + "/pt/hooks/ponytail.json", {})
        wt(self.d + "/pt/skills/z/SKILL.md", "---\nname: z\ndescription: d\n---\n")
        wj(self.d + "/pt/.claude-plugin/plugin.json", {"name": "pt"})
        inst = json.load(open(self.cfg + "/plugins/installed_plugins.json"))
        inst["plugins"]["pt@m"] = [{"installPath": self.d + "/pt"}]
        wj(self.cfg + "/plugins/installed_plugins.json", inst)
        wj(self.cfg + "/settings.json", {"enabledPlugins": {"pt@m": True}})
        pr = D.context_report(self.cwd, 14)["pruning"]
        self.assertEqual((pr["plugins_never_used"], pr["usage_not_observable"]), ([], ["pt@m"]))


if __name__ == "__main__":
    unittest.main()
