import os, shlex, shutil, subprocess, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
AAR = os.path.join(HERE, "..", "plugin", "runtime", "aar.py")
HAS_GIT = shutil.which("git") is not None

FILES = {
    "a.py": "import os\n\nclass Bar:\n    def method(self):\n        return foo(1)\n\ndef foo(x):\n    return x\n\nCONST = 3\nfoo(2)\n",
    "b.js": "export function foo(a) {\n  return a;\n}\nconst bar = () => foo(1);\n",
    "c.go": "package c\n\nfunc foo() {}\nfunc (s *S) Bar() {}\ntype Baz struct{}\n",
    "d.rs": "pub fn foo() {}\nstruct Baz;\n",
    "e.java": "public class E {\n  public static int foo(int a) { return a; }\n}\n",
    "f.c": "#define FOO 1\nstatic int foo(int a)\n{\n  return a;\n}\n",
    "g.sh": "foo() {\n  echo hi\n}\nfunction other { :; }\nfoo\n",
    "h.md": "# Title\n\n## foo\n\n```\n# not a heading foo\n```\ntext foo\n",
    "u.py": "ñandú = 'canción'\ndef año(): pass\n",
    "ignored.txt": "foo ignored\n",
    ".gitignore": "ignored.txt\n",
    "sub/deep.py": "def foo():\n    pass\n",
    "long.txt": "".join(f"line {i} alpha\n" for i in range(1, 61)),
    "dash.txt": "x -foo y\n" + "".join(f"-foo {i}\n" for i in range(40)),
    "digits.txt": "id 42\nid x\n",
}


def build(root, git=True):
    for rel, text in FILES.items():
        p = os.path.join(root, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
    with open(os.path.join(root, "bin.dat"), "wb") as f:
        f.write(b"\x00\x01foo\x00")
    if git:
        subprocess.run(["git", "init", "-q", root], check=True)


class Base(unittest.TestCase):
    git = True

    @classmethod
    def setUpClass(cls):
        cls.root = os.path.realpath(tempfile.mkdtemp())
        cls.home = tempfile.mkdtemp()
        cls.gitonly = tempfile.mkdtemp()  # PATH without rg: results must not depend on whether the machine has rg
        if HAS_GIT:
            os.symlink(shutil.which("git"), os.path.join(cls.gitonly, "git"))
        build(cls.root, cls.git)

    def q(self, *a, cwd=None, path=None, env=None):
        e = {**os.environ, "AAR_HOME": self.home, **(env or {})}
        e["PATH"] = self.gitonly if path is None else path
        p = subprocess.run([sys.executable, AAR, "q", *a], cwd=cwd or self.root, capture_output=True, text=True, env=e)
        return p.returncode, p.stdout, p.stderr


@unittest.skipUnless(HAS_GIT, "git needed")
class Modes(Base):
    def test_exists(self):
        rc, out, _ = self.q("exists", "class Bar")
        self.assertEqual(rc, 0)
        self.assertIn("yes: 1 files, 1 matching lines; first: a.py:3: class Bar:", out)
        rc, out, _ = self.q("exists", "no_such_symbol_zz")
        self.assertEqual(rc, 1)
        self.assertTrue(out.startswith("no\n"))
        self.assertIn("complete: yes", out)  # a "no" is conclusive only with complete: yes

    def test_count(self):
        rc, out, _ = self.q("count", r"\bfoo\b")
        self.assertEqual(rc, 0)
        self.assertRegex(out, r"total: \d+ matches in \d+ files \(largest first\)")
        self.assertIn("  a.py: 3", out)
        self.assertNotIn("ignored.txt", out)
        self.assertNotIn("bin.dat", out)

    def test_files_pattern_and_glob(self):
        rc, out, _ = self.q("files", "foo")
        body = out.split("\n--\n")[0].split("\n")
        self.assertEqual(rc, 0)
        self.assertEqual(body, sorted(body))
        self.assertIn("sub/deep.py", body)
        self.assertNotIn("ignored.txt", body)
        rc, out, _ = self.q("files", "--glob", "*.py")
        self.assertEqual(out.split("\n--\n")[0].split("\n"), ["a.py", "sub/deep.py", "u.py"])
        rc, out, _ = self.q("files", "foo", "--glob", "*.go")
        self.assertEqual(out.split("\n--\n")[0].strip(), "c.go")
        rc, out, _ = self.q("files", "--glob", "sub/*.py")
        self.assertEqual(out.split("\n--\n")[0].strip(), "sub/deep.py")

    def test_grep_groups_by_file_with_line_numbers(self):
        rc, out, _ = self.q("grep", "foo", "-w", "--glob", "*.py")
        self.assertEqual(rc, 0)
        self.assertIn("a.py\n  5:         return foo(1)\n  7: def foo(x):\n", out)
        self.assertIn("sub/deep.py\n  1: def foo():", out)
        rc, out, _ = self.q("grep", "FOO", "-i", "-F", "f.c")
        self.assertIn("  1: #define FOO 1", out)
        self.assertEqual(self.q("grep", "Foo", "f.c")[0], 1)  # case sensitive by default

    def test_grep_context_and_max_per_file(self):
        rc, out, _ = self.q("grep", "class Bar", "-C", "1", "a.py")
        self.assertIn("  2- \n  3: class Bar:\n  4-     def method(self):", out)
        rc, out, _ = self.q("grep", r"foo", "a.py", "--max-per-file", "1")
        self.assertIn("complete: no (--max-per-file 1 hid 2 matches)", out)
        self.assertIn("omitted: 2 matches in 1 files", out)

    def test_def_per_language(self):
        for f, line in (("a.py", "def foo(x):"), ("b.js", "export function foo(a) {"), ("c.go", "func foo() {}"), ("d.rs", "pub fn foo() {}"),
                        ("e.java", "public static int foo(int a)"), ("f.c", "static int foo(int a)"), ("g.sh", "foo() {"), ("h.md", "## foo"),
                        ("sub/deep.py", "def foo():")):
            rc, out, _ = self.q("def", "foo")
            self.assertEqual(rc, 0)
            self.assertIn(f + "\n", out)
            self.assertIn(line, out, f)
        self.assertNotIn("return foo(1)", out)  # a call is not a definition
        self.assertNotIn("  8: text foo", out)
        rc, out, _ = self.q("def", "Baz")
        self.assertIn("c.go\n  5: type Baz struct{}", out)
        self.assertIn("d.rs\n  2: struct Baz;", out)
        rc, out, _ = self.q("def", "nonexistent_sym")
        self.assertEqual(rc, 1)

    def test_refs_exclude_definitions(self):
        rc, out, _ = self.q("refs", "foo", "--glob", "*.py")
        self.assertEqual(rc, 0)
        self.assertIn("  5:         return foo(1)", out)
        self.assertIn("  11: foo(2)", out)
        self.assertNotIn("def foo", out)
        rc, out, _ = self.q("refs", "Bar", "--glob", "*.go")  # only a definition exists
        self.assertEqual(rc, 1)
        self.assertIn("1 definitions (aar q def Bar)", out)

    def test_outline_and_range(self):
        rc, out, _ = self.q("outline", "a.py")
        self.assertEqual(rc, 0)
        self.assertIn("     3  class Bar:", out)
        self.assertIn("     4      def method(self):", out)
        self.assertIn("    10  CONST = 3", out)
        rc, out, _ = self.q("outline", "h.md")
        self.assertIn("## foo", out)
        self.assertNotIn("not a heading", out)  # fenced code is skipped
        rc, out, err = self.q("outline", "digits.txt")
        self.assertEqual(rc, 2)
        self.assertIn("no rules for .txt", err)
        rc, out, _ = self.q("range", "a.py", "3", "5")
        self.assertEqual(out.split("\n--\n")[0], "     3  class Bar:\n     4      def method(self):\n     5          return foo(1)")
        self.assertIn("full search: sed -n '3,5p' a.py", out)
        rc, out, _ = self.q("range", "a.py", "10", "99")
        self.assertIn("B clipped to 11", out)
        self.assertEqual(self.q("range", "a.py", "50", "60")[0], 1)
        self.assertEqual(self.q("range", "a.py", "5", "3")[0], 2)
        self.assertEqual(self.q("range", "nope.py", "1", "2")[0], 2)
        self.assertEqual(self.q("range", "bin.dat", "1", "2")[0], 2)

    def test_map(self):
        rc, out, _ = self.q("map")
        self.assertEqual(rc, 0)
        self.assertIn("./\n", out)
        self.assertIn("  a.py: Bar, foo, CONST", out.replace("method, ", ""))
        self.assertIn("sub/\n  deep.py: foo", out)
        self.assertNotIn("ignored.txt", out)
        rc, out, _ = self.q("map", "sub")
        self.assertIn("sub/\n  deep.py: foo", out)
        rc, out, _ = self.q("map", "--budget", "200")
        self.assertIn("complete: no (page 1/", out)

    def test_pagination_omitted_counts_and_next_command(self):
        rc, out, _ = self.q("grep", r"\w+", "--budget", "200")
        self.assertEqual(rc, 0)
        self.assertIn("complete: no (page 1/", out)
        self.assertRegex(out, r"omitted: \d+ matches in \d+ files")
        self.assertIn("next page: aar q grep '\\w+' --budget 200 --page 2", out)
        self.assertIn("full search: git grep -n --untracked --exclude-standard -E -e '\\w+' --", out)
        rc2, out2, _ = self.q("grep", r"\w+", "--budget", "200", "--page", "2")
        self.assertNotEqual(out.split("\n--\n")[0], out2.split("\n--\n")[0])
        rc3, out3, _ = self.q("grep", "alpha", "long.txt", "--budget", "200", "--page", "2")
        self.assertTrue(out3.startswith("long.txt\n  "), out3)  # a file that continues on the next page gets its header again
        self.assertEqual(self.q("grep", "foo", "--page", "99")[0], 2)
        n = int(out.split("page 1/")[1].split(",")[0])
        last = self.q("grep", r"\w+", "--budget", "200", "--page", str(n))[1]
        self.assertIn("complete: no (page %d/%d" % (n, n), last)
        self.assertIn("next page: none", last)
        self.assertIn("backend: git", out)

    def test_complete_yes_when_everything_fits(self):
        out = self.q("grep", "CONST", "a.py")[1]
        self.assertIn("complete: yes\nomitted: 0 matches in 0 files\nnext page: none\nfull search: ", out)

    def test_unicode_and_binary(self):
        rc, out, _ = self.q("grep", "canción")
        self.assertIn("u.py\n  1: ñandú = 'canción'", out)
        rc, out, _ = self.q("def", "año")
        self.assertIn("u.py\n  2: def año(): pass", out)
        self.assertEqual(self.q("grep", "foo", "bin.dat")[0], 1)  # binary files are skipped
        self.assertEqual(self.q("grep", "foo", "bin.dat", "--backend", "py")[0], 1)

    def test_gitignore_honored(self):
        for b in ("git", "py"):
            out = self.q("grep", "foo ignored", "--backend", b)
            self.assertEqual(out[0], 1, b)

    def test_dash_pattern_after_double_dash(self):
        rc, out, _ = self.q("grep", "--", "-foo")
        self.assertEqual(rc, 0)
        self.assertIn("dash.txt\n  1: x -foo y", out)
        self.assertIn("-e -foo --", out)  # the printed full search is runnable as is
        rc, out, _ = self.q("grep", "--budget", "200", "-i", "--", "-FOO", "dash.txt")
        nxt = [ln for ln in out.split("\n") if ln.startswith("next page: ")][0][len("next page: aar q "):]
        self.assertEqual(nxt, "grep --budget 200 -i --page 2 -- -FOO dash.txt")  # --page must stay before `--`
        rc, out2, _ = self.q(*shlex.split(nxt))
        self.assertEqual(rc, 0)
        self.assertIn("page 2/", out2)

    def test_git_pattern_translation_is_exact_and_printed(self):
        rc, out, _ = self.q("grep", r"id \d+", "digits.txt")
        self.assertIn("-E -e 'id [0-9]+' -- digits.txt", out)  # the pattern actually executed
        for bad in (r"x[\d]", r"a\tb", r"\x41", r"\<foo"):
            rc, out, err = self.q("grep", bad)
            self.assertEqual(rc, 2, bad)
            self.assertIn("--backend py", err)
        rc, out, _ = self.q("grep", r"a\tb", "--backend", "py")  # Python re reads \t as a tab: allowed there
        self.assertEqual(rc, 1)
        self.assertEqual(self.q("grep", r"\\d", "-F")[0], 1)  # -F is never translated
        self.assertEqual(self.q("grep", r"\bfoo\b|\w+\s", "digits.txt")[0], 0)  # portable escapes pass

    def test_python_backend_counts_skips_and_is_not_complete(self):
        rc, out, _ = self.q("grep", "foo", "--backend", "py")
        self.assertEqual(rc, 0)
        self.assertIn("complete: no (1 skipped: 1 binary)", out)
        rc, out, _ = self.q("grep", "foo", "a.py", "--backend", "py")
        self.assertIn("complete: yes", out)

    def test_glob_semantics_are_the_same_in_git_and_py(self):
        for b in ("git", "py"):
            self.assertEqual(self.q("files", "foo", "--glob", "*/deep.py", "--backend", b)[1].split("\n--\n")[0].strip(), "sub/deep.py", b)
            out = self.q("grep", "foo", "--glob", "s*.py", "--backend", b)[1]
            self.assertIn("no matches", out, b)  # `s*.py` is a file-name glob: `sub/deep.py` is named deep.py
        rc, out, _ = self.q("files", "--glob", "*.p?")
        self.assertEqual(out.split("\n--\n")[0].split("\n"), ["a.py", "sub/deep.py", "u.py"])
        rc, out, err = self.q("grep", "foo", "--glob", "sub/*.py", "sub")
        self.assertEqual(rc, 2)
        self.assertIn("cannot be combined with PATH", err)
        out = self.q("grep", "foo", "--glob", "*.py", "sub")[1]
        self.assertIn("sub/deep.py", out)
        self.assertIn("':(glob)sub/**/*.py'", out)  # printed full command carries glob and path
        out = self.q("grep", "foo", "--glob", "*.py", "sub", "--backend", "py")[1]
        self.assertIn("--exclude-dir=.git", out)
        self.assertIn("'--include=*.py'", out)
        self.assertIn("-- sub", out)

    def test_bad_regex_exit_2_with_message(self):
        rc, out, err = self.q("grep", "(unclosed")
        self.assertEqual(rc, 2)
        self.assertIn("invalid regex '(unclosed'", err)
        self.assertIn("-F", err)
        self.assertEqual(self.q("grep", "(unclosed", "-F")[0], 1)  # literal is fine
        self.assertEqual(self.q("grep", "")[0], 2)
        self.assertEqual(self.q("grep", "x", "no/such/path")[0], 2)

    def test_regex_dialect_backends_agree_on_the_portable_subset(self):
        res = []
        for b in ("git", "py"):
            rc, out, _ = self.q("grep", r"id \d+|\bx$", "digits.txt", "--backend", b)
            self.assertEqual(rc, 0, b)
            res.append(out.split("\n--\n")[0])
        self.assertEqual(res[0], res[1])
        self.assertEqual(res[0], "digits.txt\n  1: id 42\n  2: id x")

    def test_lookahead_only_with_python_backend_and_errors_are_printed(self):
        rc, out, err = self.q("grep", r"foo(?=\()", "a.py", "--backend", "git")
        self.assertEqual(rc, 2)
        self.assertIn("git exit 128", err)
        self.assertIn("complete: no (backend error", out)
        rc, out, _ = self.q("grep", r"foo(?=\()", "a.py", "--backend", "py")
        self.assertEqual(rc, 0)
        self.assertIn("  5:         return foo(1)", out)

    def test_path_outside_cwd_allowed_and_reported(self):
        other = tempfile.mkdtemp()
        with open(os.path.join(other, "x.txt"), "w") as f:
            f.write("needle\n")
        rc, out, _ = self.q("grep", "needle", other)
        self.assertEqual(rc, 0)
        self.assertIn("needle", out)
        self.assertIn(f"note: path outside cwd ({self.root}): {other}", out)
        self.assertIn("backend: py", out)  # git grep cannot search outside the repo

    def test_budget_from_config(self):
        import json
        home = tempfile.mkdtemp()
        with open(os.path.join(home, "config.json"), "w") as f:
            json.dump({"retrieval": {"budget": 250}}, f)
        out = self.q("grep", r"\w+", env={"AAR_HOME": home})[1]
        self.assertIn("budget 250 bytes", out)
        self.assertIn("budget 300 bytes", self.q("grep", r"\w+", "--budget", "300", env={"AAR_HOME": home})[1])


@unittest.skipUnless(HAS_GIT, "git needed")
class Fallbacks(Base):
    def only_git_path(self):
        return self.gitonly

    def test_without_rg_uses_git_grep_then_python(self):
        rc, out, _ = self.q("grep", "CONST", "a.py", path=self.only_git_path())
        self.assertEqual(rc, 0)
        self.assertIn("backend: git", out)
        nogit = os.path.realpath(tempfile.mkdtemp())
        build(nogit, git=False)
        rc, out, _ = self.q("grep", "CONST", "a.py", cwd=nogit, path=self.only_git_path())
        self.assertEqual(rc, 0)
        self.assertIn("backend: py", out)
        self.assertIn("full search: grep -rInE --exclude-dir=.git --exclude-dir=__pycache__ --exclude-dir=node_modules --exclude-dir=venv -e CONST -- a.py", out)

    def test_skips_are_reported_for_big_binary_and_unreadable(self):
        nogit = os.path.realpath(tempfile.mkdtemp())
        build(nogit, git=False)
        with open(os.path.join(nogit, "huge.txt"), "w") as f:
            f.write("foo\n" + "x" * 5_100_000)
        locked = os.path.join(nogit, "locked")
        os.makedirs(locked)
        os.chmod(locked, 0)
        try:
            rc, out, _ = self.q("grep", "CONST", cwd=nogit)
        finally:
            os.chmod(locked, 0o755)
        self.assertEqual(rc, 0)
        why = out.split("complete: no (")[1].split(")")[0]
        self.assertIn("over 5 MB", why)
        self.assertIn("binary", why)
        if os.geteuid() != 0:
            self.assertIn("1 unreadable dirs", why)

    def test_forced_rg_missing_is_an_error(self):
        rc, out, err = self.q("grep", "x", "--backend", "rg", path=self.only_git_path())
        self.assertEqual(rc, 2)
        self.assertIn("rg is not on PATH", err)

    def test_python_walk_outside_a_repo_skips_hidden_and_binary(self):
        nogit = os.path.realpath(tempfile.mkdtemp())
        build(nogit, git=False)
        os.makedirs(os.path.join(nogit, ".hidden"))
        with open(os.path.join(nogit, ".hidden", "h.py"), "w") as f:
            f.write("def foo(): pass\n")
        rc, out, _ = self.q("files", "foo", cwd=nogit, path=self.only_git_path())
        self.assertIn("a.py", out)
        self.assertNotIn(".hidden", out)
        self.assertNotIn("bin.dat", out)
        self.assertIn("ignored.txt", out)  # shortcut: .gitignore is only honored inside a git repo

    def fake_rg(self, script):
        d = tempfile.mkdtemp()
        p = os.path.join(d, "rg")
        with open(p, "w") as f:
            f.write("#!/bin/sh\n" + script)
        os.chmod(p, 0o755)
        return d + os.pathsep + os.environ["PATH"]

    def test_rg_output_is_parsed_and_partial_failure_is_not_complete(self):
        path = self.fake_rg("printf 'b.js\\0002:  return a;\\n'; echo 'rg: ./locked: Permission denied' >&2; exit 2\n")
        rc, out, err = self.q("grep", "return", "--backend", "rg", path=path)
        self.assertEqual(rc, 0)  # matches were found
        self.assertIn("b.js\n  2:   return a;", out)
        self.assertIn("complete: no (backend error: rg exit 2: rg: ./locked: Permission denied)", out)
        self.assertIn("backend: rg", out)
        self.assertIn("full search: rg -n -e return -- .", out)
        self.assertIn("Permission denied", err)

    def test_rg_error_and_no_match_exit_codes(self):
        rc, out, err = self.q("grep", "x", "--backend", "rg", path=self.fake_rg("echo 'rg: regex parse error' >&2; exit 2\n"))
        self.assertEqual(rc, 2)
        self.assertIn("regex parse error", err)
        self.assertIn("--backend py", err)
        self.assertEqual(self.q("grep", "x", "--backend", "rg", path=self.fake_rg("exit 1\n"))[0], 1)

    def test_rg_cli_receives_flags_and_glob(self):
        log = os.path.join(tempfile.mkdtemp(), "args")
        path = self.fake_rg(f'printf "%s\\n" "$@" > {log}; exit 1\n')
        self.q("grep", "foo", "-i", "-w", "-F", "--glob", "*.py", "sub", "--backend", "rg", path=path)
        with open(log) as f:
            args = f.read().split("\n")
        for want in ("-i", "-w", "-F", "*.py", "foo", "sub"):
            self.assertIn(want, args)
        self.assertNotIn("--hidden", args)

    def test_auto_never_picks_rg(self):
        log = os.path.join(tempfile.mkdtemp(), "args")
        path = self.fake_rg(f'echo called > {log}; exit 1\n')
        rc, out, _ = self.q("grep", "foo", path=path)
        self.assertIn("backend: git", out)
        self.assertFalse(os.path.exists(log))

    @unittest.skipUnless(shutil.which("rg"), "real rg needed")
    def test_real_rg_matches_git_on_the_fixture(self):
        path = os.environ["PATH"]
        for args in (("foo",), ("-i", "-w", "foo"), ("foo", "--glob", "*.py"), ("foo", "sub")):
            g = self.q("files", *args, "--backend", "git", path=path)[1].split("\n--\n")[0]
            r = self.q("files", *args, "--backend", "rg", path=path)[1].split("\n--\n")[0]
            self.assertEqual(r, g, args)
        self.assertEqual(self.q("grep", "foo", "--backend", "rg", path=path)[1].split("\n--\n")[0],
                         self.q("grep", "foo", "--backend", "git", path=path)[1].split("\n--\n")[0])

    @unittest.skipUnless(os.environ.get("AAR_RG_BIN") and os.access(os.environ.get("AAR_RG_BIN", ""), os.X_OK), "AAR_RG_BIN must point to a real rg")
    def test_real_rg_bin_matches_git_with_dotfiles(self):
        """Optional (AAR_RG_BIN=/path/to/rg): real ripgrep vs git grep; rg skips dotfiles/dot dirs (no --hidden), still honors .gitignore."""
        d = tempfile.mkdtemp()
        bind = os.path.join(d, "bin")
        os.makedirs(bind)
        os.symlink(os.environ["AAR_RG_BIN"], os.path.join(bind, "rg"))
        repo = os.path.join(d, "r")
        os.makedirs(os.path.join(repo, ".hid"))
        os.makedirs(os.path.join(repo, "dir with space"))
        for n, t in ((".env.local", "foo dot\n"), (".hid/h.txt", "foo hid\n"), ("ign.log", "foo ign\n"), ("a.py", "foo caf\u00e9\n"),
                     ("dir with space/f f.txt", "foo sp\n")):
            open(os.path.join(repo, n), "w", encoding="utf-8").write(t)
        open(os.path.join(repo, ".gitignore"), "w").write("ign.log\n")
        open(os.path.join(repo, "bin.dat"), "wb").write(b"foo\0x\n")
        for c in (["init", "-q"], ["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "i"]):
            subprocess.run(["git", "-C", repo] + c, check=True, capture_output=True)
        path = bind + os.pathsep + os.environ["PATH"]
        # documented divergence: rg runs without --hidden, so .env.local and .hid/h.txt are not searched
        for f in (".env.local", ".hid/h.txt"):
            self.assertIn(f, self.q("files", "foo", "--backend", "git", path=path, cwd=repo)[1])
            self.assertNotIn(f, self.q("files", "foo", "--backend", "rg", path=path, cwd=repo)[1])
        self.assertIn("a.py", self.q("files", "foo", "--backend", "rg", path=path, cwd=repo)[1])
        self.assertNotIn("ign.log", self.q("files", "foo", "--backend", "rg", path=path, cwd=repo)[1])

    def test_py_find_form_does_not_unquote_a_literal_braces_pattern(self):
        out = self.q("grep", "{}", "-F", "--glob", "sub/*.py", "--backend", "py")[1]
        self.assertIn("-e '{}' {} +", out)


class Hygiene(Base):
    def test_help_and_unknown_mode(self):
        rc, out, _ = self.q("-h")
        self.assertEqual(rc, 0)
        self.assertIn("Modes: exists count files grep def refs outline range map", out)
        self.assertEqual(self.q("bogus")[0], 2)

    def test_counters_written_to_aar_home_not_elsewhere(self):
        self.q("exists", "CONST", "a.py")
        self.assertTrue(os.path.exists(os.path.join(self.home, "eff.json")))


if __name__ == "__main__":
    unittest.main()
