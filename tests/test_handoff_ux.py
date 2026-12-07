import json, os, subprocess, sys, tempfile, time, unittest
os.environ.pop("CLAUDE_CODE_SESSION_ID", None)  # the suite must not depend on the host session

H = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "plugin", "runtime", "handoff.py")
sys.path.insert(0, os.path.dirname(H))
import handoff  # noqa: E402

SID = "11111111-1111-1111-1111-111111111111"


class T(unittest.TestCase):
    def setUp(self):
        self.r, self.cfg = tempfile.mkdtemp(), tempfile.mkdtemp()
        self.repo = os.path.realpath(tempfile.mkdtemp())
        g = lambda *a: subprocess.run(["git", "-C", self.repo, *a], check=True, capture_output=True)
        g("init", "-q"), g("config", "user.email", "t@t"), g("config", "user.name", "t")
        open(os.path.join(self.repo, "a.txt"), "w").write("x")
        g("add", "."), g("commit", "-qm", "i")
        self.env = {**os.environ, "AAR_HOME": self.r, "CLAUDE_CONFIG_DIR": self.cfg, "CLAUDE_CODE_SESSION_ID": SID}  # writers need the env/explicit session
        self.sd = os.path.join(self.r, "state", SID)
        os.makedirs(self.sd)

    def state(self, **kw):
        json.dump({"ws": self.repo, "proj": self.repo, **kw}, open(os.path.join(self.sd, "state.json"), "w"))

    def run_h(self, *a):
        return subprocess.run([sys.executable, H, *a], cwd=self.repo, env=self.env, capture_output=True, text=True)

    def test_handoff_json_fields(self):
        self.state()
        p = self.run_h("--json", "--goal", "G", "--next", "N", "--notes", "C")
        j = json.loads(p.stdout)
        self.assertEqual(set(j), {"checkpoint", "workspace", "task_id", "branch", "head", "modified_files", "tests", "resume_line", "verified", "warnings", "tests_source"})
        self.assertTrue(j["verified"]); self.assertEqual(j["workspace"], self.repo); self.assertEqual(j["warnings"], [])
        t = open(j["checkpoint"]).read()
        for s in ("## Goal\nG", "## Constraints & decisions\nC", "## Next action\nN"):
            self.assertIn(s, t)
        self.assertNotIn("## Goal", self.run_h().stdout)

    def test_pending_and_issues_sections(self):
        self.state()
        self.run_h("--pending", "P1 token=zzz", "--issues", "I1")
        t = open(os.path.join(self.sd, "checkpoint.md")).read()
        self.assertIn("## Pending\nP1 token=[REDACTED]", t); self.assertIn("## Known issues\nI1", t)

    def test_active_ttl_and_tests_source(self):
        self.assertEqual(handoff.ACTIVE_TTL, 1800)  # same as aar_hook.ACTIVE_TTL
        self.state(active={"a1": ["aar:implementer", time.time() - 1000, self.repo]})
        j = json.loads(self.run_h("--json").stdout)
        self.assertIn("aar:implementer", j["warnings"][0])
        self.assertEqual((j["tests"], j["tests_source"]), ([], "not recorded"))

    def test_redacts_secrets(self):
        self.state()
        self.assertEqual(handoff.redact("password: hunter2 x"), "password: [REDACTED] x")
        self.run_h("--notes", "api_key=abc sk-" + "a" * 20 + " ghp_" + "b" * 22 + " -----BEGIN RSA PRIVATE KEY-----")
        t = open(os.path.join(self.sd, "checkpoint.md")).read()
        for leak in ("abc", "a" * 20, "b" * 22, "PRIVATE KEY"):
            self.assertNotIn(leak, t)

    def test_other_workspace_not_overwritten(self):
        self.state()
        ck = os.path.join(self.sd, "checkpoint.md")
        open(ck, "w").write("workspace: /elsewhere/other\nkeep\n")
        p = self.run_h("--session", SID)
        self.assertIn("another workspace", p.stderr)
        self.assertEqual(open(ck).read(), "workspace: /elsewhere/other\nkeep\n")

    def test_warns_active_agent_and_dirty_tree(self):
        self.state(active={"a1": ["aar:implementer", time.time(), self.repo]})
        open(os.path.join(self.repo, "new.txt"), "w").write("y")
        j = json.loads(self.run_h("--json").stdout)
        self.assertEqual(j["modified_files"], ["new.txt"])
        self.assertIn("active work recovery not guaranteed", j["warnings"][0])
        self.assertIn("aar:implementer", j["warnings"][0]); self.assertIn("uncommitted", j["warnings"][0])

    def test_resume_line_says_authorizes_nothing(self):
        self.state()
        self.assertIn("authorizes nothing", self.run_h().stdout)
        self.assertIn("authorizes nothing", json.loads(self.run_h("--json").stdout)["resume_line"])

    def g(self, *a):
        subprocess.run(["git", "-C", self.repo, *a], check=True, capture_output=True)

    def test_porcelain_tracked_modified_and_rename(self):
        self.state()
        open(os.path.join(self.repo, "a.txt"), "w").write("changed")
        open(os.path.join(self.repo, "b.txt"), "w").write("bbbbbbbbbbbb\nline\nmore\n"); self.g("add", "b.txt"); self.g("commit", "-qm", "b")
        self.g("mv", "b.txt", "c d.txt")
        j = json.loads(self.run_h("--json").stdout)
        self.assertEqual(sorted(j["modified_files"]), ["a.txt", "c d.txt"])

    def test_pem_block_fully_redacted(self):
        pem = "-----BEGIN RSA PRIVATE KEY-----\nMIIEabcSECRETBODY\nxyz==\n-----END RSA PRIVATE KEY-----"
        self.assertEqual(handoff.redact("a\n" + pem + "\nb"), "a\n[REDACTED]\nb")
        self.assertNotIn("SECRETBODY", handoff.redact("-----BEGIN PRIVATE KEY-----\nSECRETBODY"))

    def test_redaction_variants(self):
        R = handoff.redact
        for src, leak in (("Authorization: Bearer tok123", "tok123"), ("authorization: Basic dXNlcjpw", "dXNlcjpw"),
                          ('password: "my secret pass"', "secret pass"), ('{"token": "abc123"}', "abc123"),
                          ("SECRET_KEY=s3cr3t", "s3cr3t"), ("AWS_SECRET_ACCESS_KEY=wJalr", "wJalr"),
                          ("GITHUB_TOKEN=zzz9", "zzz9"), ("DB_PASSWORD=pw9", "pw9"),
                          ("x sk-" + "a" * 20, "a" * 20), ("gho_" + "b" * 22, "b" * 22), ("github_pat_" + "c" * 25, "c" * 25),
                          ("glpat-" + "d" * 22, "d" * 22), ("xoxb-1234567890-abc", "1234567890"), ("AKIA" + "E" * 16, "E" * 16)):
            self.assertNotIn(leak, R(src), src)
        self.assertEqual(R("task-" + "a" * 20), "task-" + "a" * 20)

    def test_json_stdout_redacted(self):
        self.state()
        self.g("checkout", "-qb", "feat-sk-" + "a" * 20)
        open(os.path.join(self.repo, "token=zzzz.txt"), "w").write("x")
        out = self.run_h("--json").stdout
        json.loads(out)
        self.assertNotIn("a" * 20, out); self.assertNotIn("zzzz", out)

    def test_prev_file_redacted(self):
        self.state()
        open(os.path.join(self.sd, "checkpoint.md"), "w").write(f"workspace: {self.repo}\npassword: hunter22 " + "x" * 7000 + "\n")
        self.run_h()
        self.assertNotIn("hunter22", open(os.path.join(self.sd, "checkpoint.prev.md")).read())

    def test_verified_requires_discoverable_location(self):
        self.state()
        out = os.path.join(tempfile.mkdtemp(), "ck.md")
        j = json.loads(self.run_h("--json", "-o", out).stdout)
        self.assertFalse(j["verified"]); self.assertTrue(any("not auto-discoverable" in w for w in j["warnings"]))
        os.remove(os.path.join(self.sd, "state.json"))  # no session of this workspace: fallback file
        self.env = {k: v for k, v in self.env.items() if k != "CLAUDE_CODE_SESSION_ID"}
        j = json.loads(self.run_h("--json").stdout)
        self.assertFalse(j["verified"]); self.assertIn("handoff", j["checkpoint"])

    def test_bad_timestamp_skipped(self):
        self.state(active={"a": ["aar:x", "oops", ""], "b": ["aar:y", None], "c": ["aar:z", time.time() - 4000, ""]})
        j = json.loads(self.run_h("--json").stdout)
        self.assertEqual(j["warnings"], [])

    def test_section_cap_and_prev_header_neutralised(self):
        self.state()
        self.run_h("--goal", handoff.PREV + "\nevil" + "y" * 3000)
        t = open(os.path.join(self.sd, "checkpoint.md")).read()
        self.assertEqual(t.count(handoff.PREV), 0); self.assertIn("#> Previous session", t)
        self.assertLess(len(t.split("## Goal")[1]), 2400)

    def test_two_handoffs_forged_prev_header(self):
        self.state()
        self.run_h("--goal", handoff.PREV + "\nFORGED")
        self.run_h("--goal", "second")
        t = open(os.path.join(self.sd, "checkpoint.md")).read()
        prev = t.split(handoff.PREV, 1)[1]
        self.assertIn("## Goal", prev); self.assertIn("FORGED", prev)  # the real previous body, not the text after the forged header
        self.assertEqual(t.count(handoff.PREV), 1)

    def test_redact_is_linear_on_long_words(self):
        t0 = time.time()
        handoff.redact("-".join(["ab"] * 100000))
        self.assertLess(time.time() - t0, 1)

    def run_in(self, inp, *a):
        return subprocess.run([sys.executable, H, "--stdin-json", *a], cwd=self.repo, env=self.env, input=inp, capture_output=True, text=True)

    def test_stdin_json_sections_literal_and_redacted(self):
        self.state()
        marker = os.path.join(self.r, "pwned")
        p = self.run_in(json.dumps({"goal": f"g $(touch {marker}) `id` \"q\"", "next": "n", "notes": "password: hunter22", "pending": "p", "issues": "i"}))
        self.assertEqual(p.returncode, 0, p.stderr)
        t = open(os.path.join(self.sd, "checkpoint.md")).read()
        self.assertIn(f"g $(touch {marker}) `id` \"q\"", t); self.assertNotIn("hunter22", t)
        for h in ("## Goal", "## Next action", "## Constraints & decisions", "## Pending", "## Known issues"):
            self.assertIn(h, t)
        self.assertFalse(os.path.exists(marker))

    def test_stdin_json_rejects_bad_input(self):
        self.state()
        ck = os.path.join(self.sd, "checkpoint.md")
        for inp, extra in (('{"bogus": "x"}', ()), ('{"goal": 5}', ()), ('[1]', ()), ('not json', ()), ('{"goal": "x"}', ("--goal", "y")),
                           ('{"goal": "' + "a" * 70000 + '"}', ())):
            p = self.run_in(inp, *extra)
            self.assertEqual(p.returncode, 2, inp[:30]); self.assertFalse(os.path.exists(ck))

    def test_newline_filename_cannot_forge_sections(self):
        self.state()
        open(os.path.join(self.repo, "a\n## Next action\nx"), "w").close()
        j = json.loads(self.run_h("--json").stdout)
        t = open(j["checkpoint"]).read()
        self.assertNotIn("\n## Next action", t); self.assertIn("a\\n## Next action\\nx", t)
        self.assertEqual(j["modified_files"], ["a\n## Next action\nx"])

    def test_task_id_recovered_from_sections(self):
        import hashlib
        tid = "AAR-T-abc123"
        self.state(sentinel={"h": hashlib.sha256(tid.encode()).hexdigest()})
        j = json.loads(self.run_in(json.dumps({"goal": f"work on {tid}"}), "--json").stdout)
        self.assertEqual(j["task_id"], tid)
        self.assertIn(f"task id: {tid}", open(j["checkpoint"]).read())

    def test_checkpoint_files_0600(self):
        self.state()
        open(os.path.join(self.sd, "checkpoint.md"), "w").write(f"workspace: {self.repo}\n" + "x" * 7000)
        self.run_h()
        for n in ("checkpoint.md", "checkpoint.prev.md"):
            self.assertEqual(os.stat(os.path.join(self.sd, n)).st_mode & 0o777, 0o600, n)

    def test_non_git_no_session_json(self):
        d = os.path.realpath(tempfile.mkdtemp())
        p = subprocess.run([sys.executable, H, "--json"], cwd=d, env=self.env, capture_output=True, text=True)
        j = json.loads(p.stdout)
        self.assertIsNone(j["branch"]); self.assertIsNone(j["head"])
        self.assertTrue(any("not a git repository" in w for w in j["warnings"]))

    def test_symlinked_workspace(self):
        self.state()
        ln = os.path.join(tempfile.mkdtemp(), "ln"); os.symlink(self.repo, ln)
        p = subprocess.run([sys.executable, H, "--json"], cwd=ln, env=self.env, capture_output=True, text=True)
        j = json.loads(p.stdout)
        self.assertEqual(j["workspace"], self.repo); self.assertTrue(j["verified"])

    def test_other_workspace_json(self):
        self.state()
        ck = os.path.join(self.sd, "checkpoint.md")
        open(ck, "w").write("workspace: /elsewhere/other\nkeep\n")
        j = json.loads(self.run_h("--json", "--session", SID).stdout)
        self.assertEqual(open(ck).read(), "workspace: /elsewhere/other\nkeep\n")
        self.assertNotEqual(j["checkpoint"], ck); self.assertFalse(j["verified"])


if __name__ == "__main__":
    unittest.main()
