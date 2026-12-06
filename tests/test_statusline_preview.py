"""`aar statusline` preview/help/status/errors leave AAR_HOME and CLAUDE_CONFIG_DIR untouched; --apply still installs."""
import hashlib, json, os, subprocess, sys, tempfile, unittest

AAR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "plugin", "runtime", "aar.py")


def snap(root):
    out = {}
    for d, _, fs in os.walk(root):
        for f in fs:
            p = os.path.join(d, f)
            out[os.path.relpath(p, root)] = hashlib.sha256(open(p, "rb").read()).hexdigest()
    return out


class StatuslinePreview(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.home = os.path.join(self.t.name, "aarhome")
        self.cfg = os.path.join(self.t.name, "cfg")
        os.makedirs(self.home)
        os.makedirs(self.cfg)
        self.sentinel = "/nonexistent/sentinel/plugin"
        with open(os.path.join(self.home, "plugin_root"), "w") as f:
            f.write(self.sentinel)

    def tearDown(self):
        self.t.cleanup()

    def run_aar(self, *args, stdin=None):
        env = dict(os.environ, AAR_HOME=self.home, CLAUDE_CONFIG_DIR=self.cfg)
        env.pop("CLAUDE_PLUGIN_DATA", None)
        kw = {"stdin": subprocess.DEVNULL} if stdin is None else {"input": stdin}
        return subprocess.run([sys.executable, AAR, *args], env=env, capture_output=True, text=True, timeout=30, **kw)

    def check_untouched(self, args, rc):
        before = (snap(self.home), snap(self.cfg))
        r = self.run_aar(*args)
        if rc is not None:
            self.assertEqual(r.returncode, rc, (args, r.stdout, r.stderr))
        self.assertEqual((snap(self.home), snap(self.cfg)), before, args)
        self.assertEqual(open(os.path.join(self.home, "plugin_root")).read(), self.sentinel)
        self.assertFalse(os.path.exists(os.path.join(self.home, "bin")), args)
        return r

    def test_no_side_effects(self):
        for args, rc in [(["statusline", "install"], 0), (["statusline", "install", "--wrap"], 0),
                         (["statusline", "install", "-h"], 0), (["statusline", "install", "--help"], 0),
                         (["statusline", "-h"], 0), (["statusline", "--help"], 0), (["statusline", "status"], 0),
                         (["statusline", "status", "--json"], 0), (["statusline", "install", "--bogus"], 2),
                         (["statusline", "bogus"], 2), (["statusline", "uninstall", "-h"], 0),
                         (["statusline", "status", "--bogus"], 2), (["statusline", "uninstall", "x"], 2),
                         (["ux", "settings", "-h"], 0), (["ux", "menu", "-h"], 0), (["ux", "lifecycle", "status", "-h"], None)]:
            with self.subTest(args=args):
                self.check_untouched(args, rc)

    def test_help_prints_usage_and_errors_go_to_stderr(self):
        self.assertIn("usage", self.run_aar("statusline", "-h").stdout.lower())
        r = self.run_aar("statusline", "bogus")
        self.assertIn("usage", r.stderr.lower())
        self.assertEqual(r.stdout, "")

    def test_apply_writes_shim_and_settings(self):
        r = self.run_aar("statusline", "install", "--apply")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(os.path.isfile(os.path.join(self.home, "bin", "statusline.py")))
        self.assertNotEqual(open(os.path.join(self.home, "plugin_root")).read(), self.sentinel)
        cfg = json.load(open(os.path.join(self.cfg, "settings.json")))
        self.assertIn("statusline.py", cfg["statusLine"]["command"])

    def test_bare_statusline_renders_stdin(self):
        r = self.run_aar("statusline", stdin=json.dumps({"model": {"display_name": "M"}, "workspace": {"current_dir": "/x"}}))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(r.stdout.strip())
        self.assertNotIn("error", r.stdout)


if __name__ == "__main__":
    unittest.main()
