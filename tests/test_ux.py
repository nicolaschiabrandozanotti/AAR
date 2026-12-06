"""aar ux core: menu, i18n, curated settings. Temp AAR_HOME / CLAUDE_CONFIG_DIR only."""
import contextlib, io, json, os, subprocess, sys, tempfile, unittest
from unittest import mock

RUNTIME = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "plugin", "runtime")
sys.path.insert(0, RUNTIME)
import ux  # noqa: E402

IDS = ["optimize", "config", "skills", "metrics", "context", "learn", "statusline", "doctor", "restore", "help", "exit"]


class UxCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = {"AAR_HOME": os.path.join(self.tmp.name, "home"), "CLAUDE_CONFIG_DIR": os.path.join(self.tmp.name, "cfg")}
        p = mock.patch.dict(os.environ, self.env)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(self.tmp.cleanup)

    def run_main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = ux.main(list(argv))
        return rc, out.getvalue(), err.getvalue()

    def cfg_path(self):
        return os.path.join(self.env["AAR_HOME"], "config.json")


class TestMenu(UxCase):
    def test_menu_pages_within_limits(self):
        m = ux.menu("en")
        seen = set()
        for pg in m["pages"]:
            self.assertLessEqual(len(pg["options"]), 4)
            self.assertGreaterEqual(len(pg["options"]), 2)
            self.assertLessEqual(len(pg["header"]), 12)
            seen |= {o["id"] for o in pg["options"]}
        self.assertTrue(set(IDS) <= seen)
        self.assertIn("exit", seen)
        self.assertEqual([e["id"] for e in ux.MENU], IDS)

    def test_menu_es_labels_differ_and_complete(self):
        for k, v in ux.STR.items():
            self.assertTrue(v.get("en") and v.get("es"), k)
        for e in ux.MENU:
            self.assertIn(e["label_key"], ux.STR)
        self.assertNotEqual(ux.menu("en")["pages"][0]["options"][0]["label"], ux.menu("es")["pages"][0]["options"][0]["label"])

    def test_lang_env_auto(self):
        with mock.patch.dict(os.environ, {"LANG": "es_AR.UTF-8"}, clear=False):
            os.environ.pop("LC_ALL", None)
            self.assertEqual(ux.lang(None), "es")
            self.assertEqual(ux.lang("en"), "en")
        with mock.patch.dict(os.environ, {"LANG": "C"}, clear=False):
            os.environ.pop("LC_ALL", None)
            self.assertEqual(ux.lang(None), "en")

    def test_lang_config(self):
        self.assertEqual(self.run_main("settings", "set", "ux.lang", "es")[0], 0)
        with mock.patch.dict(os.environ, {"LANG": "C"}):
            os.environ.pop("LC_ALL", None)
            self.assertEqual(ux.lang(None), "es")

    def test_menu_json_cli(self):
        rc, out, _ = self.run_main("menu", "--json", "--lang", "es")
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["lang"], "es")


class TestSettings(UxCase):
    def test_settings_set_rejects_uncurated(self):
        for k in ("run.enabled", "roles.scout.model", "learn.enabled"):
            rc, _, err = self.run_main("settings", "set", k, "true")
            self.assertNotEqual(rc, 0, k)
        self.assertFalse(os.path.exists(self.cfg_path()))

    def test_settings_set_validates_choice(self):
        self.assertNotEqual(self.run_main("settings", "set", "profile", "turbo")[0], 0)
        self.assertNotEqual(self.run_main("settings", "set", "loop_guard.threshold", "99")[0], 0)
        self.assertFalse(os.path.exists(self.cfg_path()))
        self.assertEqual(self.run_main("settings", "set", "profile", "economy")[0], 0)
        self.assertEqual(json.load(open(self.cfg_path()))["profile"], "economy")
        self.assertEqual(self.run_main("settings", "set", "lifecycle.cooldown_turns", "9")[0], 0)

    def test_settings_list_current(self):
        self.run_main("settings", "set", "profile", "precision")
        rc, out, _ = self.run_main("settings", "--json", "--lang", "es")
        d = {s["key"]: s for s in json.loads(out)["settings"]}
        self.assertEqual(d["profile"]["current"], "precision")
        self.assertEqual(d["profile"]["default"], "balanced")
        self.assertTrue(d["output_filter.enabled"]["experimental"])
        self.assertNotIn("run.enabled", d)
        self.assertTrue(all(s["purpose"] and s["risk"] for s in d.values()))

    def test_settings_defaults_unchanged(self):
        d = json.load(open(os.path.join(RUNTIME, "defaults.json")))
        self.assertIs(d["run"]["enabled"], False)
        self.assertIs(d["output_filter"]["enabled"], False)
        self.assertIs(d["learn"]["enabled"], False)
        self.assertEqual(d["profile"], "balanced")
        self.assertEqual(d["ux"], {"lang": "auto"})

    def test_missing_backend_module(self):
        with mock.patch.dict(sys.modules, {"ux_optimize": None, "lifecycle": None}):
            for sub in ("optimize", "restore", "lifecycle"):
                rc, _, err = self.run_main(sub)
                self.assertEqual(rc, 2, sub)
                self.assertTrue(err)


class TestReview(UxCase):
    def test_intermixed_options(self):
        self.assertEqual(self.run_main("settings", "--json", "set", "profile", "economy")[0], 0)
        self.assertEqual(self.run_main("settings", "--lang", "es", "set", "profile", "precision")[0], 0)
        with open(self.cfg_path()) as f:
            self.assertEqual(json.load(f)["profile"], "precision")

    def test_import_error_inside_backend_propagates(self):
        d = os.path.join(self.tmp.name, "stub")
        os.makedirs(d)
        with open(os.path.join(d, "lifecycle.py"), "w") as f:
            f.write("import nonexistent_dep_xyz\n")
        sys.modules.pop("lifecycle", None)
        with mock.patch.object(sys, "path", [d] + sys.path):
            with self.assertRaises(ImportError):
                self.run_main("lifecycle")
        sys.modules.pop("lifecycle", None)

    def test_loop_guard_record(self):
        self.assertEqual(self.run_main("settings", "set", "loop_guard.mode", "record")[0], 0)

    def test_readonly_entries(self):
        rc, out, _ = self.run_main("settings", "--json")
        ro = {r["key"]: r for r in json.loads(out)["readonly"]}
        self.assertIn("communication.modes", ro)
        self.assertIn("statusline", ro)
        self.assertIn("/aar:statusline", ro["statusline"]["note"])

    def test_more_uncurated_rejected(self):
        for k in ("profile.x", "prices_usd_per_mtok.sonnet", "permissions", "ux.protect"):
            self.assertNotEqual(self.run_main("settings", "set", k, "1")[0], 0, k)
        self.assertFalse(os.path.exists(self.cfg_path()))

    def test_read_only_commands_write_nothing(self):
        for a in (("menu",), ("settings",), ("settings", "--json")):
            self.run_main(*a)
        self.assertFalse(os.path.exists(self.env["AAR_HOME"]) and os.listdir(self.env["AAR_HOME"]))

    def test_lang_arg_overrides_config(self):
        self.run_main("settings", "set", "ux.lang", "es")
        self.assertEqual(json.loads(self.run_main("menu", "--json", "--lang", "en")[1])["lang"], "en")


class TestCli(UxCase):
    def test_cli_ux_passthrough(self):
        r = subprocess.run([sys.executable, os.path.join(RUNTIME, "aar.py"), "ux", "menu", "--json"],
                           capture_output=True, text=True, env={**os.environ, **self.env})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["lang"] in ("en", "es"), True)


if __name__ == "__main__":
    unittest.main()
