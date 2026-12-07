"""Portability, config validation, corrupt state and fail-open behaviour (no model, stdlib only)."""
import json, os, shutil, subprocess, sys, tempfile, time, unittest
os.environ.pop("CLAUDE_CODE_SESSION_ID", None)  # the suite must not depend on the host session

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
RUNTIME = os.path.join(ROOT, "plugin", "runtime")
HOOK = os.path.join(RUNTIME, "aar_hook.py")
AAR = os.path.join(RUNTIME, "aar.py")
sys.path.insert(0, RUNTIME)
import aarlib as A  # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp()
        self.h = os.path.join(self.t, "h")
        self.cfg = os.path.join(self.t, "c")
        self.env = {**os.environ, "AAR_HOME": self.h, "CLAUDE_CONFIG_DIR": self.cfg}
        self.env.pop("CLAUDE_PLUGIN_DATA", None)
        self.addCleanup(shutil.rmtree, self.t, True)

    def hook(self, ev="PostToolUse", env=None, hook=HOOK, **kw):
        d = {"session_id": "s1", "cwd": self.t, "hook_event_name": ev, **kw}
        return subprocess.run([sys.executable, hook], input=json.dumps(d), capture_output=True, text=True,
                              env={**self.env, **(env or {})})

    def cli(self, *a):
        return subprocess.run([sys.executable, AAR, *a], capture_output=True, text=True, env=self.env)

    def state(self, name):
        with open(os.path.join(self.h, "state", "s1", name)) as f:
            return json.load(f)


class Paths(Base):
    def test_aar_home_resolution(self):
        e = dict(os.environ)
        try:
            for k in ("AAR_HOME", "CLAUDE_PLUGIN_DATA"):
                os.environ.pop(k, None)
            os.environ["CLAUDE_CONFIG_DIR"] = self.cfg
            self.assertEqual(A.aar_home(), os.path.join(self.cfg, "aar-data"))
            os.makedirs(os.path.join(self.cfg, "plugins", "data", "aar-aar"))
            self.assertEqual(A.aar_home(), os.path.join(self.cfg, "plugins", "data", "aar-aar"))
            os.environ["CLAUDE_PLUGIN_DATA"] = "/x/data"
            self.assertEqual(A.aar_home(), "/x/data")
            os.environ["AAR_HOME"] = "/y/home"
            self.assertEqual(A.aar_home(), "/y/home")
            del os.environ["CLAUDE_CONFIG_DIR"]
            os.environ.pop("AAR_HOME"); os.environ.pop("CLAUDE_PLUGIN_DATA")
            self.assertEqual(A.config_dir(), os.path.join(os.path.expanduser("~"), ".claude"))
        finally:
            os.environ.clear(); os.environ.update(e)

    def test_hook_uses_plugin_data_env(self):
        data = os.path.join(self.t, "plugdata")
        self.env.pop("AAR_HOME")
        r = self.hook(env={"CLAUDE_PLUGIN_DATA": data}, tool_name="Bash", tool_response="x")
        self.assertEqual(r.returncode, 0)
        self.assertTrue(os.path.exists(os.path.join(data, "state", "s1", "budget.json")))

    def test_invalid_session_ids_ignored(self):
        for sid in ("../x", "a/b", "a\\b", ".hid", ""):
            r = self.hook(session_id=sid, tool_name="Bash", tool_response="x")
            self.assertEqual((r.returncode, r.stdout), (0, ""), sid)
        self.assertFalse(os.path.exists(os.path.join(self.h, "state")))


class Locking(Base):
    def test_hook_without_fcntl_falls_back_to_lockfile(self):
        stub = os.path.join(self.t, "stub"); os.makedirs(stub)
        with open(os.path.join(stub, "fcntl.py"), "w") as f:
            f.write("raise ImportError('simulated: no fcntl')\n")
        for _ in range(3):
            r = self.hook(env={"PYTHONPATH": stub}, tool_name="Bash", tool_response="xxxx")
            self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.state("budget.json")["ops"], 3)
        self.assertFalse(os.path.exists(os.path.join(self.h, "state", "s1", ".lock.excl")))

    def test_excl_backend_contention_and_stale(self):
        p = os.path.join(self.t, ".lock")
        a = A.FileLock(p, 0.2, backend="excl").acquire()
        self.assertTrue(a.locked)
        b = A.FileLock(p, 0.1, backend="excl").acquire()
        self.assertFalse(b.locked)  # timeout: caller must skip writes
        a.release()
        c = A.FileLock(p, 0.1, backend="excl").acquire()
        self.assertTrue(c.locked)
        c.f = None
        os.utime(p + ".excl", (time.time() - 60, time.time() - 60))  # dead holder: stale after 10 s
        d = A.FileLock(p, 0.1, backend="excl").acquire()
        self.assertTrue(d.locked)
        d.release()
        self.assertFalse(os.path.exists(p + ".excl"))

    @unittest.skipUnless(A.fcntl, "POSIX")
    def test_fcntl_backend_contention(self):
        p = os.path.join(self.t, ".lock")
        a = A.FileLock(p, 0.2).acquire()
        self.assertTrue(a.locked)
        b = A.FileLock(p, 0.1).acquire()
        self.assertFalse(b.locked)
        a.release(); b.release()
        self.assertTrue(A.FileLock(p, 0.1).acquire().locked)

    def test_atomic_write_retries_permission_error(self):
        p = os.path.join(self.t, "f.json")
        real, calls = os.replace, []

        def flaky(a, b):
            calls.append(1)
            if len(calls) < 3:
                raise PermissionError("busy")
            return real(a, b)
        os.replace = flaky
        try:
            A.atomic_write(p, "{}")
        finally:
            os.replace = real
        self.assertEqual((len(calls), open(p).read()), (3, "{}"))
        self.assertEqual([x for x in os.listdir(self.t) if x.endswith(".tmp")], [])


class FailOpen(Base):
    def test_hook_without_aarlib_exits_clean(self):
        d = os.path.join(self.t, "broken"); os.makedirs(d)
        shutil.copy(HOOK, d)
        r = self.hook(hook=os.path.join(d, "aar_hook.py"), tool_name="Bash", tool_response="x")
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "", ""))

    def test_hook_garbage_stdin(self):
        r = subprocess.run([sys.executable, HOOK], input="not json", capture_output=True, text=True, env=self.env)
        self.assertEqual((r.returncode, r.stdout), (0, ""))

    @unittest.skipUnless(shutil.which("bash"), "needs bash")
    def test_hooks_json_command_without_python(self):
        with open(os.path.join(ROOT, "plugin", "hooks", "hooks.json")) as f:
            cmds = {h["command"] for evs in json.load(f)["hooks"].values() for e in evs for h in e["hooks"]}
        self.assertEqual(len(cmds), 1)
        cmd = cmds.pop()
        self.assertIn('"${CLAUDE_PLUGIN_ROOT}', cmd)  # quoted (spaces in paths)
        empty = os.path.join(self.t, "nobin"); os.makedirs(empty)
        r = subprocess.run([shutil.which("bash"), "-c", cmd], input="{}", capture_output=True, text=True,
                           env={"PATH": empty, "CLAUDE_PLUGIN_ROOT": os.path.abspath(os.path.join(ROOT, "plugin"))})
        self.assertEqual((r.returncode, r.stdout), (0, ""))
        r = subprocess.run([shutil.which("bash"), "-c", cmd], capture_output=True, text=True, input=json.dumps(
            {"session_id": "s1", "hook_event_name": "PostToolUse", "tool_name": "Bash", "tool_response": "x"}),
            env={**self.env, "CLAUDE_PLUGIN_ROOT": os.path.abspath(os.path.join(ROOT, "plugin"))})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.state("budget.json")["ops"], 1)  # real run through the manifest command
        ev = json.dumps({"session_id": "s1", "hook_event_name": "PostToolUse", "tool_name": "Bash", "tool_response": "x"})
        penv = {**self.env, "CLAUDE_PLUGIN_ROOT": os.path.abspath(os.path.join(ROOT, "plugin"))}
        only = os.path.join(self.t, "onlypy"); os.makedirs(only)  # PATH with a `python` 3.x and no python3
        os.symlink(sys.executable, os.path.join(only, "python"))
        r = subprocess.run([shutil.which("bash"), "-c", cmd], capture_output=True, text=True, input=ev, env={**penv, "PATH": only})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.state("budget.json")["ops"], 2)  # ran through the `python` fallback
        old = os.path.join(self.t, "oldpy"); os.makedirs(old)  # simulated python < 3.9: exits 1 on the version probe
        with open(os.path.join(old, "python"), "w") as f:
            f.write("#!/bin/sh\nexit 1\n")
        os.chmod(os.path.join(old, "python"), 0o755)
        r = subprocess.run([shutil.which("bash"), "-c", cmd], capture_output=True, text=True, input=ev, env={**penv, "PATH": old})
        self.assertEqual((r.returncode, r.stdout), (0, ""))
        self.assertEqual(self.state("budget.json")["ops"], 2)  # hook not executed

    def test_corrupt_state_files_recovered(self):
        os.makedirs(os.path.join(self.h, "state", "s1"))
        for n, raw in (("state.json", "{x"), ("budget.json", "[1]"), ("canary.json", "\x00\x01"), ("events.json", '"s"')):
            with open(os.path.join(self.h, "state", "s1", n), "w") as f:
                f.write(raw)
        r = self.hook(tool_name="Bash", tool_response="x")
        self.assertEqual(r.returncode, 0)
        self.assertEqual(self.state("budget.json")["ops"], 1)
        self.assertEqual(self.state("canary.json"), {"checks": {}})
        self.assertEqual(self.state("state.json"), {})

    def test_state_dir_unwritable_is_fail_open(self):
        open(os.path.join(self.t, "h"), "w").close()  # AAR_HOME is a file: cannot create state
        r = self.hook(tool_name="Bash", tool_response="x")
        self.assertEqual((r.returncode, r.stdout), (0, ""))

    def test_off_flag_and_env(self):
        os.makedirs(self.h)
        open(os.path.join(self.h, "OFF"), "w").close()
        self.assertEqual(self.hook(tool_name="Bash", tool_response="x").returncode, 0)
        self.assertFalse(os.path.exists(os.path.join(self.h, "state")))
        os.remove(os.path.join(self.h, "OFF"))
        self.hook(env={"AAR_OFF": "1"}, tool_name="Bash", tool_response="x")
        self.assertFalse(os.path.exists(os.path.join(self.h, "state")))


class Config(Base):
    def put(self, data, raw=False):
        os.makedirs(self.h, exist_ok=True)
        with open(os.path.join(self.h, "config.json"), "w") as f:
            f.write(data if raw else json.dumps(data))

    def load(self):
        e = dict(os.environ)
        os.environ["AAR_HOME"] = self.h
        try:
            return A.load_config()
        finally:
            os.environ.clear(); os.environ.update(e)

    def test_defaults_valid(self):
        with open(os.path.join(RUNTIME, "defaults.json")) as f:
            self.assertEqual(A.validate(json.load(f)), [])
        cfg, probs = self.load()
        self.assertEqual((cfg["budget_ops"], cfg["budget_tokens_est"], cfg["retention_days"]), (8, 10000, 14))
        self.assertEqual(cfg["abs_tokens"], {"monitor": 150000, "warning": 250000, "critical": 400000})
        self.assertEqual(probs, [])

    def test_invalid_values_ignored_valid_kept(self):
        self.put({"budget_ops": "ocho", "retention_days": 30, "abs_tokens": {"monitor": 9, "warning": 5}, "zzz": 1})
        cfg, probs = self.load()
        self.assertEqual((cfg["budget_ops"], cfg["retention_days"]), (8, 30))
        self.assertTrue(any("budget_ops" in p and "integer" in p for p in probs), probs)
        self.assertTrue(any("zzz" in p for p in probs), probs)
        self.assertTrue(any("monitor" in p for p in probs), probs)
        self.assertEqual(cfg["abs_tokens"]["critical"], 400000)

    def test_unreadable_config_falls_back(self):
        for raw in ("{nope", "[1]", ""):
            self.put(raw, raw=True)
            cfg, probs = self.load()
            self.assertEqual(cfg["budget_ops"], 8)
            self.assertEqual(len(probs), 1, raw)

    def test_hook_applies_user_budget(self):
        self.put({"budget_ops": 2})
        self.hook(tool_name="Bash", tool_response="x")
        r = self.hook(tool_name="Bash", tool_response="x")
        self.assertIn("direct discovery = 2 ops", r.stdout)

    def test_hook_survives_invalid_config(self):
        self.put("{broken", raw=True)
        r = self.hook(tool_name="Bash", tool_response="x")
        self.assertEqual((r.returncode, self.state("budget.json")["ops"]), (0, 1))

    def test_config_not_in_model_context(self):
        self.put({"statusline": {"wrap_command": "echo SECRETCMD"}, "budget_ops": 3})
        r = self.hook("SessionStart", source="startup")
        self.assertNotIn("SECRETCMD", r.stdout)
        self.assertNotIn("abs_tokens", r.stdout)


class Cli(Base):
    def test_config_set_show_validate(self):
        r = self.cli("config", "set", "budget_ops", "12")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.load(open(os.path.join(self.h, "config.json"))), {"budget_ops": 12})
        shown = json.loads(self.cli("config", "show").stdout)
        self.assertEqual(shown["budget_ops"], 12)
        self.assertEqual(self.cli("config", "validate").returncode, 0)
        self.cli("config", "set", "abs_tokens.monitor", "100000")
        self.assertEqual(json.load(open(os.path.join(self.h, "config.json")))["abs_tokens"], {"monitor": 100000})
        self.cli("config", "set", "statusline.wrap_command", "echo hi")
        self.cli("config", "set", "prices_usd_per_mtok.claude-x.in", "1.5")
        self.assertEqual(self.cli("config", "validate").returncode, 0)

    def test_config_set_rejects(self):
        cases = (("budget_ops", "abc", "integer"), ("budget_ops", "0", "range"), ("retention_days", "99999", "range"),
                 ("nope", "1", "unknown key"), ("abs_tokens.monitor", "999999999", "range"),
                 ("abs_tokens.monitor", "300000", "monitor < warning"), ("roles.scout.effort", "turbo", "one of"),
                 ("prices_usd_per_mtok.m.in", "-1", ">= 0"))
        for k, v, msg in cases:
            r = self.cli("config", "set", k, v)
            self.assertEqual(r.returncode, 2, (k, v, r.stderr))
            self.assertIn(msg, r.stderr, (k, v))
        self.assertFalse(os.path.exists(os.path.join(self.h, "config.json")))  # nothing written on error

    def test_config_validate_reports(self):
        os.makedirs(self.h)
        with open(os.path.join(self.h, "config.json"), "w") as f:
            json.dump({"budget_ops": -1}, f)
        r = self.cli("config", "validate")
        self.assertEqual(r.returncode, 1)
        self.assertIn("budget_ops", r.stdout)
        with open(os.path.join(self.h, "config.json"), "w") as f:
            f.write("{bad")
        self.assertEqual(self.cli("config", "set", "budget_ops", "3").returncode, 1)  # never clobbers an unreadable file
        self.assertEqual(open(os.path.join(self.h, "config.json")).read(), "{bad")

    def test_on_off_allow_deny_status(self):
        self.assertIn("AAR OFF", self.cli("off").stdout)
        self.assertTrue(os.path.exists(os.path.join(self.h, "OFF")))
        self.assertIn("OFF: on", self.cli("status").stdout)
        self.cli("on")
        self.assertFalse(os.path.exists(os.path.join(self.h, "OFF")))
        self.cli("allow-edit", "--ttl", "1")
        self.assertIn("expira", self.cli("status").stdout)
        self.cli("deny-edit")
        self.assertIn("ALLOW_MAIN_EDIT: off", self.cli("status").stdout)
        self.assertEqual(self.cli("allow-edit", "../x").returncode, 2)
        self.assertNotEqual(self.cli("allow-edit", "s1", "--ttl", "x").returncode, 0)
        self.assertNotEqual(self.cli("allow-edit", "s1", "--ttl", "0").returncode, 0)

    def test_doctor_and_settings_detection(self):
        os.makedirs(self.cfg)
        with open(os.path.join(self.cfg, "settings.json"), "w") as f:
            json.dump({"enabledPlugins": {"aar@aar": True},
                       "statusLine": {"type": "command", "command": 'python3 "/p/runtime/statusline.py"'}}, f)
        r = self.cli("doctor")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("OK   plugin aar@aar enabled", r.stdout)
        self.assertIn("AAR statusline configured", r.stdout)
        self.assertIn("AAR_HOME writable", r.stdout)
        self.assertIn("settings: statusline wired", self.cli("status").stdout)

    def test_doctor_unwritable_home(self):
        open(os.path.join(self.t, "h"), "w").close()
        r = self.cli("doctor")
        self.assertEqual(r.returncode, 1)
        self.assertIn("FAIL AAR_HOME not writable", r.stdout)

    def test_metrics_subcommand(self):
        r = self.cli("metrics", "--last-session")
        self.assertEqual(r.returncode, 1)
        self.assertIn("no session found", r.stderr)
        self.assertNotEqual(self.cli("metrics", "--mark", "ghost", "success").returncode, 0)  # unknown session: refused
        os.makedirs(os.path.join(self.h, "state", "s1"), exist_ok=True)
        self.assertEqual(self.cli("metrics", "--mark", "s1", "success", "--note", "ok").returncode, 0)
        self.assertEqual(self.state("outcome.json")["outcome"], "success")


class Syntax(unittest.TestCase):
    def test_python39_syntax(self):
        import ast
        for n in os.listdir(RUNTIME):
            if n.endswith(".py"):
                with open(os.path.join(RUNTIME, n), encoding="utf-8") as f:
                    ast.parse(f.read(), n, feature_version=(3, 9))


if __name__ == "__main__":
    unittest.main()
