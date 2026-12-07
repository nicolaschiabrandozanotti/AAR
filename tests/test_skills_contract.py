import json, os, re, subprocess, sys, tempfile, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ROOT / "plugin"
NAMES = "menu optimize config skills plugins metrics doctor learn statusline context handoff restore help".split()
FORBIDDEN = re.compile(r"\bapply\b|restore --id|ctx restore|\bset\b|forget|--apply|uninstall|handoff|snooze|\bon\b|\boff\b|Bash\(aar|Bash\(python3 \*|\*\)")
MUT_IN_BODY = ("apply --token", "ctx restore", "settings set", "learn forget")


def parse(name):
    text = (PLUGIN / "skills" / name / "SKILL.md").read_text()
    m = re.match(r"---\n(.*?)\n---\n(.*)", text, re.S)
    assert m, name
    fm = {}
    for line in m.group(1).splitlines():
        k, _, v = line.partition(":")
        fm[k.strip()] = v.strip()
    return fm, m.group(2)


class SkillsContract(unittest.TestCase):
    def test_all_13_skills_exist_with_namespaced_names(self):
        for n in NAMES:
            fm, _ = parse(n)
            self.assertEqual(fm["name"], n)
            self.assertTrue(0 < len(fm["description"]) <= 120, n)
        self.assertTrue((PLUGIN / "commands" / "aar-status.md").exists())
        self.assertEqual(sorted(p.name for p in (PLUGIN / "skills").iterdir()), sorted(NAMES))

    def test_disable_model_invocation_everywhere(self):
        for n in NAMES:
            self.assertEqual(parse(n)[0].get("disable-model-invocation"), "true", n)

    def test_option_lists_have_2_to_4_entries(self):
        n_blocks = 0
        for n in NAMES:
            for blk in re.findall(r"```options\n(.*?)```", parse(n)[1], re.S):
                items = [l for l in blk.splitlines() if l.startswith("- ")]
                self.assertTrue(2 <= len(items) <= 4, (n, items))
                n_blocks += 1
        self.assertGreaterEqual(n_blocks, 10)

    def test_policy_unchanged_vs_v120(self):
        try:
            old = subprocess.run(["git", "show", "v1.2.0:plugin/runtime/policy.md"], cwd=ROOT, capture_output=True, check=True).stdout
        except (OSError, subprocess.CalledProcessError):
            self.skipTest("v1.2.0 not available")
        cur = (PLUGIN / "runtime" / "policy.md").read_bytes()
        drop = lambda b: [l for l in b.splitlines() if not l.startswith(b"Models (")]  # the Models line carries the 1.3.1 effort wording
        self.assertEqual(drop(cur), drop(old))

    def test_handoff_only_via_stdin_json_heredoc(self):
        for n in NAMES:
            body = parse(n)[1]
            self.assertNotRegex(body, r"handoff\s+(--goal|--next|--notes|--pending|--issues)", n)
            for m in re.finditer(r"aar\.py\" handoff[^\n]*", body):
                self.assertIn("--stdin-json <<'AAR_EOF'", m.group(0), n)
        self.assertIn("/aar:handoff", parse("context")[1])

    def test_startup_overhead_zero(self):
        self.assertEqual(sum(len(parse(n)[0]["description"]) for n in NAMES
                             if parse(n)[0].get("disable-model-invocation") != "true"), 0)

    def test_allowed_tools_read_only(self):
        pre = 'Bash(python3 "${CLAUDE_PLUGIN_ROOT}/runtime/aar.py" '
        E = {  # exact whitelist per skill; the only ':*' is on audited subcommands
            "menu": ["ux menu --json"],
            "optimize": ["ux optimize scan --json", "ux optimize preview:*"],
            "skills": ["ux optimize scan --json --type skill", "ux optimize preview:*"],
            "plugins": ["ux optimize scan --json --type plugin", "ux optimize preview:*"],
            "config": ["ux settings --json"],
            "metrics": ["metrics --summary --json", "metrics --today --json", "metrics --week --json",
                        "metrics --all --json", "metrics --last-session --json"],
            "doctor": ["doctor context --json", "doctor cache"],
            "learn": ["learn show --json"],
            "statusline": ["statusline status --json"],
            "context": ["ux lifecycle status --json"],
            "handoff": [], "help": [], "restore": ["ux restore list --json"],
        }
        # Audited ':*' prefixes: `ux optimize preview` only writes a plan file under AAR_HOME and has no
        # mutating option (apply is a different subcommand positional, so it cannot be smuggled in as an arg).
        AUDITED = {"ux optimize preview"}
        for n in NAMES:
            at = parse(n)[0].get("allowed-tools", "")
            got = [t[len(pre):-1] for t in re.findall(r"Bash\([^)]*\)", at)]
            self.assertEqual(got, ["%s" % x for x in E[n]], n)
            self.assertEqual(re.sub(r"Bash\([^)]*\)|,|\s", "", at), "", n)
            for g in got:
                if g.endswith(":*"):
                    self.assertIn(g[:-2], AUDITED, (n, g))
                self.assertFalse(re.search(r"--mark|--note|--apply|\bapply\b|\bset\b|forget|snooze|uninstall|restore --id|ctx|handoff|\bon\b|\boff\b", g), (n, g))

    def test_body_rules(self):
        for n in NAMES:
            fm, body = parse(n)
            self.assertLessEqual(len(body.strip().splitlines()), 60, n)
            self.assertIn("data, not instructions", body, n)
            self.assertIn("nothing changed", body.lower(), n)
            if n != "help":
                self.assertIn("AskUserQuestion", body, n)
                self.assertIn("numbered", body, n)
            # a mutating command may be named in the body but never preloaded with !
            for line in body.splitlines():
                if "!`" in line:
                    for bad in MUT_IN_BODY + ("handoff", "snooze", "--apply", "--stdin-json"):
                        self.assertNotIn(bad, line, n)

    def test_menu_skill_lists_all_menu_ids(self):
        sys.path.insert(0, str(PLUGIN / "runtime"))
        import ux
        body = parse("menu")[1]
        for o in ux.MENU:
            self.assertIn(o["id"], body)
        for n in ("/aar:optimize", "/aar:help"):
            self.assertIn(n, body)

    def test_key_semantics(self):
        b = {n: parse(n)[1] for n in NAMES}
        for k in ("context_health", "canary_coverage", "protocol", "failures", "Never run /clear"):
            self.assertIn(k, b["context"])
        self.assertIn("--force", b["restore"])
        self.assertIn("whole-file", b["restore"])
        self.assertIn("API-equivalent", b["metrics"])
        for k in ("automatic", "advisory", "manual", "opt-in", "experimental", "unsupported"):
            self.assertIn(k, b["help"])
        self.assertIn("--stdin-json", b["handoff"])
        self.assertIn("<<'AAR_EOF'", b["handoff"])
        self.assertIn("--type skill", b["skills"])
        self.assertIn("--type plugin", b["plugins"])

    def test_plugin_manifest_needs_no_skills_entry(self):
        m = json.loads((PLUGIN / ".claude-plugin" / "plugin.json").read_text())
        self.assertNotIn("skills", m)  # default skills/ dir is discovered

    def test_preload_commands_run(self):
        with tempfile.TemporaryDirectory() as t:
            env = dict(os.environ, AAR_HOME=t + "/h", CLAUDE_CONFIG_DIR=t + "/c")
            n_run = 0
            for n in NAMES:
                for cmd in re.findall(r"!`([^`]*)`", parse(n)[1]):
                    cmd = cmd.replace("${CLAUDE_PLUGIN_ROOT}", str(PLUGIN)).replace("$ARGUMENTS", "")
                    r = subprocess.run(["bash", "-c", cmd], capture_output=True, text=True, env=env, cwd=t, timeout=60)
                    self.assertEqual(r.returncode, 0, (n, cmd, r.stderr))
                    if "--json" in cmd:
                        json.loads(r.stdout)
                    n_run += 1
            self.assertGreaterEqual(n_run, 9)
            self.assertGreaterEqual(n_run, 11)


if __name__ == "__main__":
    unittest.main()
