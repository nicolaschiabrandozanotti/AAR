"""aar evidence on a temporary git repo."""
import io, contextlib, os, shutil, subprocess, sys, tempfile, unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "plugin", "runtime"))
import evidence as E


def sh(cwd, *a):
    return subprocess.run(a, cwd=cwd, check=True, capture_output=True, text=True,
                          env=dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")).stdout


class T(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.r = self.d + "/repo"
        os.makedirs(self.r)
        sh(self.r, "git", "init", "-q", "-b", "main")
        self.w("a.py", "x = 1\n")
        sh(self.r, "git", "add", "-A")
        sh(self.r, "git", "commit", "-qm", "base")
        self.base = sh(self.r, "git", "rev-parse", "HEAD").strip()

    def w(self, name, text, binary=False):
        p = os.path.join(self.r, name)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb" if binary else "w") as f:
            f.write(text)

    def commit(self, msg):
        sh(self.r, "git", "add", "-A")
        sh(self.r, "git", "commit", "-qm", msg)

    def build(self, **k):
        return E.build(self.r, self.base, "HEAD", **k)

    def test_scope_stat_diff_and_omissions(self):
        self.w("a.py", "x = 2\n")
        self.w("ñandú/b.py", "print('héllo')\n")
        self.w("big.txt", "line\n" * 4000)
        self.w("p.lock", "")
        self.w("package-lock.json", "{}\n" * 5)
        self.w("img.bin", b"\x00\x01\x02\xff", binary=True)
        self.commit("change things")
        t = self.build(max_diff_kb=2)
        self.assertIn("change things", t)
        self.assertIn("a.py", t.split("## Diffstat")[1])
        self.assertIn("-x = 1\n+x = 2", t)
        self.assertIn("héllo", t)
        self.assertRegex(t, r"\[omitted: big\.txt \(\d+ diff lines\), reason: over the 2 KB diff budget")
        self.assertIn("[omitted: img.bin (binary), reason: binary file]", t)
        self.assertIn("[omitted: package-lock.json", t)
        self.assertNotIn("line\nline\nline\nline", t)

    def test_diff_order_code_tests_docs(self):
        for n in ("docs/z.md", "README.md", "tests/test_a.py", "plugin/runtime/x.py", "tool.sh", "a.py"):
            self.w(n, "new\n")
        self.commit("order")
        t = self.build()
        self.assertIn("## Diff (code first, then tests, then docs)", t)
        d = t.split("## Diff (code first")[1]
        pos = [d.index("diff --git a/" + n) for n in ("plugin/runtime/x.py", "a.py", "tool.sh", "tests/test_a.py", "README.md", "docs/z.md")]
        self.assertEqual(pos, sorted(pos))

    def test_no_changes(self):
        t = self.build()
        self.assertIn("(no commits)", t)
        self.assertIn("(no changes)", t)

    def test_run_exit_and_tail(self):
        t = self.build(runs=["seq 1 100", "echo oops >&2; exit 3"])
        self.assertIn("$ seq 1 100\nexit: 0\n    71\n", t)
        self.assertIn("    100\n", t)
        self.assertNotIn("    70\n", t)
        self.assertIn("exit: 3\n    oops", t)

    def test_run_timeout(self):
        old = E.RUN_TIMEOUT
        E.RUN_TIMEOUT = 1
        self.addCleanup(setattr, E, "RUN_TIMEOUT", old)
        t = self.build(runs=["echo before; sleep 5"])
        self.assertIn("exit: timeout after 1 s", t)

    def test_referenced_files(self):
        small, big = self.d + "/f.md", self.d + "/d.md"
        open(small, "w").write("small finding\n")
        open(big, "w").write("z" * 9000)
        t = self.build(findings=small, decisions=big)
        self.assertIn("small finding", t)
        self.assertIn("d.md (9000 bytes, not inlined", t)
        self.assertNotIn("z" * 100, t)
        self.assertIn("[missing]", self.build(findings=self.d + "/nope.md"))

    def test_read_only_and_cli(self):
        before = sh(self.r, "git", "status", "--porcelain=v2", "--branch") + sh(self.r, "git", "rev-parse", "HEAD")
        out = self.d + "/pack.md"
        b = io.StringIO()
        with contextlib.redirect_stdout(b):
            rc = E.main(["--repo", self.r, "--base", self.base, "--out", out, "--run", "true"])
        self.assertEqual(rc, 0)
        self.assertTrue(os.path.isfile(out))
        self.assertEqual(before, sh(self.r, "git", "status", "--porcelain=v2", "--branch") + sh(self.r, "git", "rev-parse", "HEAD"))
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(E.main(["--repo", self.r, "--base", "no-such-ref"]), 2)

    def test_aar_wiring(self):
        import aar
        b = io.StringIO()
        with contextlib.redirect_stdout(b):
            rc = aar.main(["evidence", "--repo", self.r, "--base", self.base])
        self.assertEqual(rc, 0)
        self.assertIn("# Evidence pack", b.getvalue())


if __name__ == "__main__":
    unittest.main()
