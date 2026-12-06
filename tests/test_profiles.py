"""aar ctx / aar profile / aar launch: plan protections, reversible apply, restore. Temp config dir, project and AAR_HOME only."""
import contextlib, errno, hashlib, io, json, os, shutil, stat, sys, tempfile, time, unittest
from unittest import mock

RUNTIME = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "plugin", "runtime")
sys.path.insert(0, RUNTIME)
import aarlib as A  # noqa: E402
import doctor as D  # noqa: E402
import profiles as P  # noqa: E402

DESC = "x" * 400


def skill(root, name, desc=DESC):
    os.makedirs(os.path.join(root, "skills", name), exist_ok=True)
    with open(os.path.join(root, "skills", name, "SKILL.md"), "w") as f:
        f.write(f"---\nname: {name}\ndescription: {desc}\n---\nbody\n")


def make_fixture(root, transcripts=6):
    """root/{cfg,project,home}: fake plugins (alpha, beta unused; used; security-x; aar), a user skill and N transcripts."""
    cfg, proj, home = (os.path.join(root, n) for n in ("cfg", "project", "home"))
    for d in (cfg, proj, home):
        os.makedirs(d, exist_ok=True)
    inst, ep = {}, {}
    for n in ("alpha", "beta", "used", "sec-security", "aar"):
        ip = os.path.join(cfg, "plugins", "cache", "m", n, "1")
        skill(ip, n + "-skill")
        inst[n + "@m"] = [{"scope": "user", "installPath": ip}]
        ep[n + "@m"] = True
    with open(os.path.join(cfg, "settings.json"), "w") as f:
        json.dump({"enabledPlugins": ep, "theme": "dark"}, f)
    os.makedirs(os.path.join(cfg, "plugins"), exist_ok=True)
    with open(os.path.join(cfg, "plugins", "installed_plugins.json"), "w") as f:
        json.dump({"version": 2, "plugins": inst}, f)
    skill(cfg, "lonely")
    pd = os.path.join(cfg, "projects", D.slug(os.path.abspath(proj)))
    os.makedirs(pd, exist_ok=True)
    for i in range(transcripts):
        with open(os.path.join(pd, f"s{i}.jsonl"), "w") as f:
            f.write(json.dumps({"message": {"content": [{"type": "tool_use", "name": "Skill", "input": {"skill": "used:used-skill"}}]}}) + "\n")
    return cfg, proj, home


def tree(root):
    out = {}
    for d, _, fs in os.walk(root):
        for f in fs:
            p = os.path.join(d, f)
            out[os.path.relpath(p, root)] = hashlib.sha256(open(p, "rb").read()).hexdigest()
    return out


class Base(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.cfg, self.proj, self.home = make_fixture(self.root)
        self.old = dict(os.environ)
        os.environ["CLAUDE_CONFIG_DIR"], os.environ["AAR_HOME"] = self.cfg, os.path.join(self.home, "aar")
        os.environ.pop("AAR_PROJECTS", None)
        self.local = os.path.join(self.proj, ".claude", "settings.local.json")

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.old)
        shutil.rmtree(self.root, ignore_errors=True)

    def run_main(self, *args):
        o, e = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(o), contextlib.redirect_stderr(e):
            rc = P.main(list(args) + ["--project", self.proj])
        return rc, o.getvalue(), e.getvalue()

    def plan(self, *extra):
        rc, out, _ = self.run_main("ctx", "plan", *extra)
        self.assertEqual(rc, 0)
        return json.loads(out)

    def plan_file(self, plan):
        p = os.path.join(self.root, "plan.json")
        json.dump(plan, open(p, "w"))
        return p

    def write_local(self, text):
        os.makedirs(os.path.dirname(self.local), exist_ok=True)
        open(self.local, "w").write(text)


class PlanTests(Base):
    def keys(self, plan):
        return {c["key"] for c in plan["changes"]}

    def test_plan_protects_security_aar_used(self):
        pl = self.plan()
        self.assertEqual(self.keys(pl), {"enabledPlugins.alpha@m", "enabledPlugins.beta@m", "skillOverrides.lonely"})
        prot = {x["name"]: x["why"] for x in pl["protected"]}
        self.assertEqual(prot["sec-security@m"], "security plugin")
        self.assertEqual(prot["aar@m"], "aar itself")
        self.assertEqual(prot["used@m"], "used in window")
        self.assertGreater(pl["estimate_tokens_saved"], 0)
        for c in pl["changes"]:
            self.assertTrue(c["reason"] and c["risk"] and "uses" in c["evidence"])

    def test_allow_and_keep(self):
        pl = self.plan("--allow", "sec-security", "--keep", "alpha")
        self.assertIn("enabledPlugins.sec-security@m", self.keys(pl))
        self.assertNotIn("enabledPlugins.alpha@m", self.keys(pl))
        self.assertTrue(next(c for c in pl["changes"] if "sec-security" in c["key"])["risk"].startswith("high"))

    def test_insufficient_sample_proposes_nothing(self):
        pd = os.path.join(self.cfg, "projects", D.slug(self.proj))
        for f in os.listdir(pd):
            if f != "s0.jsonl":
                os.remove(os.path.join(pd, f))
        self.assertEqual(self.plan()["changes"], [])

    def test_connectors_disabled_only_when_unused(self):
        json.dump({"claudeAiMcpEverConnected": ["claude.ai Trello"]}, open(os.path.join(self.cfg, ".claude.json"), "w"))
        self.assertIn("disableClaudeAiConnectors", self.keys(self.plan()))
        pd = os.path.join(self.cfg, "projects", D.slug(self.proj))
        open(os.path.join(pd, "s0.jsonl"), "a").write(json.dumps({"message": {"content": [{"type": "tool_use", "name": "mcp__claude_ai_Trello__list", "input": {}}]}}) + "\n")
        pl = self.plan()
        self.assertNotIn("disableClaudeAiConnectors", self.keys(pl))
        self.assertIn("claude.ai connectors", {x["name"] for x in pl["protected"]})

    def test_inventory_json(self):
        rc, out, _ = self.run_main("ctx", "inventory", "--json")
        inv = json.loads(out)
        self.assertEqual(rc, 0)
        self.assertEqual({p["name"] for p in inv["plugins"]}, {"alpha@m", "beta@m", "used@m", "sec-security@m", "aar@m"})
        self.assertIn("user", {s["source"] for s in inv["skills"]})
        self.assertIn("plugin", {s["source"] for s in inv["skills"]})


class ApplyTests(Base):
    def test_dry_run_writes_nothing(self):
        before = tree(self.root)
        rc, out, _ = self.run_main("ctx", "apply", self.plan_file(self.plan()))
        self.assertEqual(rc, 0)
        self.assertIn("+++ b/settings.local.json", out)
        self.assertIn("dry run", out)
        self.assertFalse(os.path.exists(self.local))
        self.assertFalse(os.path.exists(os.path.join(self.home, "aar")))
        self.assertEqual(tree(self.root), {**before, "plan.json": tree(self.root)["plan.json"]})

    def test_apply_restore_byte_identical(self):
        orig = '{ "permissions":{"allow":["Bash(ls)"]},\n  "enabledPlugins": {"alpha@m": true}  }\n\n'
        self.write_local(orig)
        cfg_before = tree(self.cfg)
        pf = self.plan_file(self.plan())
        self.assertEqual(self.run_main("ctx", "apply", pf, "--yes")[0], 0)
        now = json.load(open(self.local))
        self.assertIs(now["enabledPlugins"]["alpha@m"], False)
        self.assertEqual(now["permissions"], {"allow": ["Bash(ls)"]})
        self.assertEqual(now["skillOverrides"], {"lonely": "name-only"})
        rc, out, _ = self.run_main("ctx", "validate")
        self.assertEqual(rc, 0, out)
        self.assertIn("OK   enabledPlugins.beta@m", out)
        self.assertEqual(self.run_main("ctx", "restore")[0], 0)
        self.assertEqual(open(self.local, "rb").read(), orig.encode())
        self.assertEqual(tree(self.cfg), cfg_before)  # ~/.claude equivalent never touched

    def test_absent_file_restore_deletes(self):
        self.assertFalse(os.path.exists(os.path.dirname(self.local)))
        self.assertEqual(self.run_main("ctx", "apply", self.plan_file(self.plan()), "--yes")[0], 0)
        self.assertTrue(os.path.isfile(self.local))
        self.assertEqual(self.run_main("ctx", "restore")[0], 0)
        self.assertFalse(os.path.exists(self.local))
        self.assertFalse(os.path.exists(os.path.dirname(self.local)))

    def test_restore_idempotent(self):
        self.run_main("ctx", "apply", self.plan_file(self.plan()), "--yes")
        self.assertEqual(self.run_main("ctx", "restore")[0], 0)
        rc, out, _ = self.run_main("ctx", "restore")
        self.assertEqual(rc, 0)
        self.assertIn("already restored", out)
        self.assertFalse(os.path.exists(self.local))

    def test_concurrent_modification_refused(self):
        pf = self.plan_file(self.plan())
        self.write_local('{"model": "opus"}\n')  # changed after plan
        rc, _, err = self.run_main("ctx", "apply", pf, "--yes")
        self.assertEqual(rc, 1)
        self.assertIn("changed since", err)
        self.assertEqual(open(self.local).read(), '{"model": "opus"}\n')

    def test_restore_refused_after_later_edit_unless_force(self):
        orig = '{"model": "opus"}\n'
        self.write_local(orig)
        self.run_main("ctx", "apply", self.plan_file(self.plan()), "--yes")
        self.write_local('{"edited": true}\n')
        rc, _, err = self.run_main("ctx", "restore")
        self.assertEqual(rc, 1)
        self.assertIn("modified after apply", err)
        self.assertEqual(open(self.local).read(), '{"edited": true}\n')
        self.assertEqual(self.run_main("ctx", "restore", "--force")[0], 0)
        self.assertEqual(open(self.local).read(), orig)

    def test_invalid_json_refused(self):
        for bad in ("{not json", "[1, 2]"):
            self.write_local(bad)
            rc, _, err = self.run_main("ctx", "apply", self.plan_file(self.plan()), "--yes")
            self.assertEqual(rc, 1, bad)
            self.assertIn("nothing written", err)
            self.assertEqual(open(self.local).read(), bad)
        self.assertFalse(os.path.exists(os.path.join(self.home, "aar", "profiles")))

    def test_tampered_plan_refused(self):
        pl = self.plan()
        for bad in ({"path": ["permissions", "allow"], "value": ["Bash(*)"]}, {"path": ["enabledPlugins", "x@m"], "value": True},
                    {"path": ["hooks"], "value": {}}, {"path": ["env", "PATH"], "value": "/x"}):
            pl["changes"] = [{"key": "k", **bad}]
            rc, _, err = self.run_main("ctx", "apply", self.plan_file(pl), "--yes")
            self.assertEqual(rc, 2, bad)
            self.assertIn("invalid plan", err)
        self.assertFalse(os.path.exists(self.local))

    def test_plan_for_other_project_refused(self):
        pl = self.plan()
        pl["cwd"] = "/somewhere/else"
        self.assertEqual(self.run_main("ctx", "apply", self.plan_file(pl), "--yes")[0], 1)

    def test_writes_only_project_claude_and_aar_home(self):
        before = tree(self.root)
        self.run_main("ctx", "apply", self.plan_file(self.plan()), "--yes")
        new = set(tree(self.root)) - set(before) - {"plan.json"}
        self.assertTrue(new)
        for rel in new:
            self.assertTrue(rel.startswith(("project/.claude/", "home/aar/profiles/")), rel)
        self.assertEqual({k: v for k, v in tree(self.root).items() if k in before}, before)


class ProfileTests(Base):
    def test_invalid_profile_name(self):
        rc, _, err = self.run_main("profile", "apply", "turbo", "--yes")
        self.assertEqual(rc, 1)
        self.assertIn("unknown profile", err)
        self.assertFalse(os.path.exists(self.local))

    def test_balanced_writes_nothing(self):
        rc, out, _ = self.run_main("profile", "apply", "balanced", "--yes")
        self.assertEqual(rc, 0)
        self.assertIn("nothing to change", out)
        self.assertFalse(os.path.exists(self.local))

    def test_economy_dry_then_apply_then_restore(self):
        rc, out, _ = self.run_main("profile", "apply", "economy")
        self.assertIn("dry run", out)
        self.assertFalse(os.path.exists(self.local))
        self.run_main("profile", "apply", "economy", "--yes")
        self.assertEqual(json.load(open(self.local)), {"model": "sonnet", "effortLevel": "medium", "subagentPromptCacheTtl": "5m"})
        self.run_main("ctx", "restore")
        self.assertFalse(os.path.exists(self.local))

    def test_table_valid_and_launch(self):
        self.assertEqual(A.validate(A.load_json(os.path.join(RUNTIME, "defaults.json"), {})), [])
        self.assertEqual(P.launch_cmd("precision"), ["claude", "--model", "opus", "--effort", "high"])
        self.assertEqual(P.launch_cmd("balanced"), ["claude"])
        rc, out, _ = self.run_main("launch", "economy", "--print")
        self.assertEqual((rc, out.strip()), (0, "claude --model sonnet --effort medium"))
        self.assertEqual(self.run_main("launch", "nope")[0], 1)


class ReviewFixTests(Base):
    def apply(self, *extra):
        return self.run_main("ctx", "apply", self.plan_file(self.plan()), "--yes", *extra)

    def test_refuses_missing_project_home_and_config_dir(self):
        pf = self.plan_file(self.plan())
        ghost = os.path.join(self.root, "typo")
        for proj in (ghost, self.root, self.cfg, os.path.join(self.cfg, "sub")):
            if proj == self.root:
                os.environ["HOME"] = self.root
            os.makedirs(proj, exist_ok=True) if proj != ghost else None
            o, e = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(o), contextlib.redirect_stderr(e):
                pl = dict(self.plan(), cwd=proj, target=P.local_path(proj))
                json.dump(pl, open(pf, "w"))
                rc = P.main(["ctx", "apply", pf, "--yes", "--project", proj])
                rc2 = P.main(["ctx", "restore", "--project", proj])
            self.assertEqual((rc, rc2), (1, 1), proj)
            self.assertFalse(os.path.exists(os.path.join(proj, ".claude")), proj)
        self.assertFalse(os.path.exists(ghost))
        self.assertFalse(os.path.exists(os.path.join(self.home, "aar", "profiles")))

    def test_restore_reports_real_failures(self):
        self.apply()
        with mock.patch.object(P.os, "remove", side_effect=PermissionError(errno.EACCES, "denied")):
            rc, _, err = self.run_main("ctx", "restore")
        self.assertEqual(rc, 1)
        self.assertIn("cannot remove", err)
        self.assertTrue(os.path.exists(self.local))
        self.assertFalse(P.find_manifest(self.proj)["restored"])

    def test_restore_keeps_nonempty_dir(self):
        self.apply()
        open(os.path.join(self.proj, ".claude", "other.json"), "w").close()
        self.assertEqual(self.run_main("ctx", "restore")[0], 0)
        self.assertTrue(os.path.isdir(os.path.join(self.proj, ".claude")))
        self.assertTrue(P.find_manifest(self.proj)["restored"])

    def test_file_mode_preserved(self):
        self.write_local("{}\n")
        os.chmod(self.local, 0o600)
        self.apply()
        self.assertEqual(stat.S_IMODE(os.stat(self.local).st_mode), 0o600)
        os.chmod(self.local, 0o600)
        self.run_main("ctx", "restore")
        self.assertEqual(stat.S_IMODE(os.stat(self.local).st_mode), 0o600)

    def test_malformed_plans_exit_2(self):
        good = self.plan()
        for bad in ([], "x", {"changes": 5}, dict(good, changes=["x"]), dict(good, changes=[None])):
            rc, out, err = self.run_main("ctx", "apply", self.plan_file(bad), "--yes")
            self.assertEqual(rc, 2, bad)
            self.assertIn("invalid plan", err)
            self.assertNotIn("Traceback", err)
        open(os.path.join(self.root, "plan.json"), "w").write("{nope")
        self.assertEqual(self.run_main("ctx", "apply", os.path.join(self.root, "plan.json"))[0], 2)
        self.assertEqual(self.run_main("ctx", "validate", "--plan", self.plan_file([]))[0], 2)

    def test_restore_picks_newest_unrestored(self):
        self.apply()
        first = P.find_manifest(self.proj)["id"]
        time.sleep(0.01)
        pl = P.profile_plan("economy", self.proj)
        self.assertEqual(self.run_main("ctx", "apply", self.plan_file(pl), "--yes")[0], 0)
        self.assertEqual(self.run_main("ctx", "restore")[0], 0)  # second apply undone
        self.assertNotIn("model", json.load(open(self.local)))
        rc, out, _ = self.run_main("ctx", "restore")  # now the first one, not "already restored"
        self.assertEqual(rc, 0)
        self.assertIn(first, out)
        self.assertFalse(os.path.exists(self.local))

    def test_restore_lock(self):
        self.apply()
        lk = P.lock(self.proj)
        try:
            with mock.patch.object(P, "LOCK_TIMEOUT", 0.05):
                rc, _, err = self.run_main("ctx", "restore")
        finally:
            lk.release()
        self.assertEqual(rc, 1)
        self.assertIn("lock", err)

    def test_user_config_overrides_profile(self):
        os.makedirs(os.environ["AAR_HOME"], exist_ok=True)
        json.dump({"profiles": {"economy": {"model": "haiku"}}}, open(os.path.join(os.environ["AAR_HOME"], "config.json"), "w"))
        self.assertEqual(P.launch_cmd("economy"), ["claude", "--model", "haiku", "--effort", "medium"])

    def test_cli_routes_every_profile_form(self):
        import subprocess
        for args in ([], ["bogus"], ["apply"]):
            r = subprocess.run([sys.executable, "-B", os.path.join(RUNTIME, "aar.py"), "profile"] + args, capture_output=True, text=True, env=dict(os.environ))
            self.assertEqual(r.returncode, 2, args)
            self.assertIn("usage", r.stderr)


class GitRootTests(Base):
    """Claude Code >= 2.1.211 reads/writes settings.local.json at the git root (worktree: main checkout's root)."""
    def setUp(self):
        super().setUp()
        os.environ.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull, XDG_CONFIG_HOME=os.path.join(self.root, "xdg"))  # a developer's global excludes must not hide the warning
        self.repo = os.path.realpath(os.path.join(self.root, "repo"))
        os.makedirs(os.path.join(self.repo, "a", "b"))
        self.git(self.repo, "init", "-q")
        open(os.path.join(self.repo, "f"), "w").close()
        self.git(self.repo, "add", "f")
        self.git(self.repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x")
        self.target = os.path.join(self.repo, ".claude", "settings.local.json")

    def git(self, cwd, *a):
        import subprocess
        subprocess.run(["git", "-C", cwd, *a], check=True, capture_output=True)

    def apply_at(self, d, *extra):
        o, e = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(o), contextlib.redirect_stderr(e):
            rc = P.main(["profile", "apply", "economy", "--project", d, *extra])
        return rc, o.getvalue(), e.getvalue()

    def test_subdir_start_targets_repo_root_and_restores_from_anywhere(self):
        sub = os.path.join(self.repo, "a", "b")
        self.assertEqual(P.local_path(sub), self.target)
        rc, out, _ = self.apply_at(sub)
        self.assertIn(f"target {self.target}", out)
        rc, out, _ = self.apply_at(sub, "--yes")
        self.assertEqual(rc, 0)
        self.assertTrue(os.path.exists(self.target))
        self.assertFalse(os.path.exists(os.path.join(sub, ".claude")))
        o = io.StringIO()
        with contextlib.redirect_stdout(o):
            self.assertEqual(P.main(["ctx", "restore", "--project", self.repo]), 0)  # applied from a/b, restored from the root
        self.assertFalse(os.path.exists(self.target))

    def test_worktree_start_targets_main_checkout(self):
        wt = os.path.join(self.root, "wt")
        self.git(self.repo, "worktree", "add", "-q", wt, "-b", "w")
        self.assertEqual(P.local_path(wt), self.target)
        self.assertEqual(self.apply_at(wt, "--yes")[0], 0)
        self.assertTrue(os.path.exists(self.target))
        self.assertFalse(os.path.exists(os.path.join(wt, ".claude")))
        self.assertEqual(P.manifests(wt)[0]["target"], self.target)

    def test_merged_reads_root_and_cwd_project_settings_root_wins(self):
        sub = os.path.join(self.repo, "a", "b")
        for d, v in ((sub, {"model": "sub", "theme": "sub"}), (self.repo, {"model": "root"})):
            os.makedirs(os.path.join(d, ".claude"))
            json.dump(v, open(os.path.join(d, ".claude", "settings.json"), "w"))
        m = P.merged(sub)
        self.assertEqual((m["model"], m["theme"]), ("root", "sub"))

    def test_outside_git_falls_back_to_cwd(self):
        self.assertEqual(P.local_path(self.proj), os.path.join(self.proj, ".claude", "settings.local.json"))

    def test_symlinked_claude_dir_is_refused(self):
        elsewhere = os.path.join(self.root, "elsewhere")
        os.makedirs(elsewhere)
        os.symlink(elsewhere, os.path.join(self.repo, ".claude"))
        rc, _, err = self.apply_at(self.repo, "--yes")
        self.assertEqual(rc, 1)
        self.assertIn("outside the project root", err)
        self.assertEqual(os.listdir(elsewhere), [])

    def test_not_ignored_warns_and_ignored_does_not(self):
        rc, _, err = self.apply_at(self.repo)
        self.assertIn("may be committed", err)
        self.assertFalse(os.path.exists(os.path.join(self.repo, ".gitignore")))  # never edited
        with open(os.path.join(self.repo, ".git", "info", "exclude"), "a") as f:
            f.write(".claude/settings.local.json\n")
        self.assertNotIn("may be committed", self.apply_at(self.repo)[2])


class LaunchExecTests(Base):
    def test_exec_rejects_unsafe_values_before_exec(self):
        os.makedirs(os.environ["AAR_HOME"], exist_ok=True)
        for bad in ("--dangerous", "a b", "x;y", "$(id)"):
            json.dump({"profiles": {"economy": {"model": bad}}}, open(os.path.join(os.environ["AAR_HOME"], "config.json"), "w"))
            with mock.patch.object(P.os, "execvp") as ex:
                rc, _, err = self.run_main("launch", "economy", "--exec")
            self.assertEqual(rc, 2, bad)
            ex.assert_not_called()
        json.dump({"profiles": {"economy": {"model": "claude-opus-4-5[1m]", "effortLevel": "high"}}}, open(os.path.join(os.environ["AAR_HOME"], "config.json"), "w"))
        with mock.patch.object(P.os, "execvp") as ex:
            self.assertEqual(self.run_main("launch", "economy", "--exec")[0], 0)
        ex.assert_called_once()


if __name__ == "__main__":
    unittest.main()
