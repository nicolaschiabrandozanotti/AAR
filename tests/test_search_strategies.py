"""The search strategies the coach recommends must not hide results or errors. Deterministic fixture repo (unicode names and
content, a binary file, a nested ignored dir, a malformed JSON file); rg/fd/ast-grep tests are skipped when absent."""
import collections, json, os, re, shutil, subprocess, tempfile, unittest

ENV = dict(os.environ, LC_ALL="C.UTF-8", GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
PAT = "needle"
RECORDS = [{"id": 1, "name": "Ñandú", "note": None, "tags": ["a", "ü"], "extra": "x"},
           {"id": 2, "name": "plain", "note": "", "tags": [], "extra": "y"},
           {"id": 3, "name": "日本語", "note": "emoji \U0001F600", "tags": None, "extra": "z"}]


def run(cwd, cmd, shell=False):
    r = subprocess.run(cmd, cwd=cwd, shell=shell, executable="/bin/bash" if shell else None, capture_output=True, text=True, env=ENV, stdin=subprocess.DEVNULL)
    return r.returncode, r.stdout, r.stderr


def files_of(out):  # `file:line:text` or `file:count` -> file
    return {l.split(":", 1)[0] for l in out.splitlines() if l}


class Fixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = tempfile.mkdtemp()
        cls.r = cls.d + "/repo"
        def w(n, t, m="w"):
            os.makedirs(os.path.dirname(os.path.join(cls.r, n)), exist_ok=True)
            with open(os.path.join(cls.r, n), m) as f:
                f.write(t)
        w("src/a.py", "x = 1  # needle\nneedle again\nnothing\n")
        w("src/ñandú.txt", "línea needle ü\nsin nada\nneedle needle\n")
        w("docs/日本語.md", "needle 日本語\n")
        w("docs/none.md", "no match here\n")
        w("bin/blob.dat", b"\x00\x01needle\x00\xff\xfe", "wb")
        w("ign/deep/ignored.txt", "needle in ignored dir\nneedle\n")
        w(".gitignore", "ign/\n")
        w("data/ok.json", json.dumps(RECORDS, ensure_ascii=False))
        w("data/bad.json", '[{"id": 1, "name": ')
        w("words.txt", "b\na\nb\nc\nb\na\nñ\nñ\n")
        for c in (["git", "init", "-q", "-b", "main"], ["git", "add", "-A"], ["git", "commit", "-qm", "fixture"]):
            subprocess.run(c, cwd=cls.r, check=True, capture_output=True, env=ENV)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.d, True)

    def sh(self, cmd):
        return run(self.r, cmd, shell=True)

    def words(self):
        with open(self.r + "/words.txt", encoding="utf-8") as f:
            return f.read().splitlines()


class Grep(Fixture):
    def test_l_set_equals_files_in_full_output(self):
        _, full, _ = self.sh("grep -rIn %s src docs bin ign" % PAT)
        _, lst, _ = self.sh("grep -rIl %s src docs bin ign" % PAT)
        self.assertEqual(set(lst.splitlines()), files_of(full))
        self.assertEqual(set(lst.splitlines()), {"src/a.py", "src/ñandú.txt", "docs/日本語.md", "ign/deep/ignored.txt"})

    def test_binary_file_is_listed_by_l_and_flagged_in_full_output(self):
        _, lst, _ = self.sh("grep -rl %s bin" % PAT)
        self.assertEqual(lst.split(), ["bin/blob.dat"])
        rc, full, err = self.sh("grep -rn %s bin" % PAT)
        self.assertEqual(rc, 0)
        self.assertIn("blob.dat", full + err)  # GNU grep reports `binary file matches` (stdout or stderr by version): never silently dropped
        _, skipped, _ = self.sh("grep -rIl %s bin" % PAT)
        self.assertEqual(skipped, "")

    def test_c_sums_equal_full_line_counts(self):
        _, full, _ = self.sh("grep -rIn %s src docs ign" % PAT)
        _, cnt, _ = self.sh("grep -rIc %s src docs ign" % PAT)
        per = {l.rsplit(":", 1)[0]: int(l.rsplit(":", 1)[1]) for l in cnt.splitlines()}
        self.assertEqual(sum(per.values()), len(full.splitlines()))
        by_file = collections.Counter(l.split(":", 1)[0] for l in full.splitlines())
        self.assertEqual({k: v for k, v in per.items() if v}, dict(by_file))
        self.assertEqual(per["src/ñandú.txt"], 2)  # a line with two matches counts once

    def test_exit_codes_grep(self):
        self.assertEqual(self.sh("grep -q %s src/a.py" % PAT)[0], 0)
        self.assertEqual(self.sh("grep -q absentpattern src/a.py")[0], 1)
        rc, _, err = self.sh("grep -q %s no_such_file" % PAT)
        self.assertEqual(rc, 2)
        self.assertTrue(err)
        self.assertEqual(self.sh("grep -q '[' src/a.py")[0], 2)  # invalid regex

    def test_exit_codes_git_grep(self):
        self.assertEqual(self.sh("git grep -q %s" % PAT)[0], 0)
        self.assertEqual(self.sh("git grep -q absentpattern")[0], 1)
        rc, _, err = self.sh("git grep -q -e '['")
        self.assertNotIn(rc, (0, 1))  # git reports usage/regex errors as 128, never as 'no match'
        self.assertTrue(err)

    def test_git_grep_l_matches_full_and_skips_ignored(self):
        _, full, _ = self.sh("git grep -In %s" % PAT)
        _, lst, _ = self.sh("git grep -Il %s" % PAT)
        self.assertEqual(set(lst.splitlines()), files_of(full))
        self.assertNotIn("ign/deep/ignored.txt", lst)  # tracked-files scope: ignored dir excluded, unlike grep -r
        _, c, _ = self.sh("git grep -Ic %s" % PAT)
        self.assertEqual(sum(int(l.rsplit(":", 1)[1]) for l in c.splitlines()), len(full.splitlines()))

    def test_head_masks_exit_code_without_pipefail(self):
        self.assertEqual(self.sh("grep %s no_such_file | head -n1" % PAT)[0], 0)      # error hidden
        self.assertEqual(self.sh("grep absentpattern src/a.py | head -n1")[0], 0)     # 'no match' hidden
        self.assertEqual(self.sh("set -o pipefail; grep %s no_such_file | head -n1" % PAT)[0], 2)
        self.assertEqual(self.sh("set -o pipefail; grep absentpattern src/a.py | head -n1")[0], 1)

    def test_head_truncates_silently_and_count_says_so(self):
        _, head, _ = self.sh("grep -rIn %s src docs ign | head -n1" % PAT)
        _, cnt, _ = self.sh("grep -rIn %s src docs ign | wc -l" % PAT)
        self.assertEqual(len(head.splitlines()), 1)
        self.assertGreater(int(cnt), 1)

    def test_sed_range_equals_slice_and_cat(self):
        text = self.words()
        self.assertEqual(self.sh("sed -n 2,4p words.txt")[1].splitlines(), text[1:4])
        self.assertEqual(self.sh("cat words.txt")[1].splitlines(), text)
        self.assertEqual(int(self.sh("wc -l < words.txt")[1]), len(text))
        self.assertEqual(self.sh("awk 'NR>=2 && NR<=4' words.txt")[1].splitlines(), text[1:4])

    def test_find_scoped_lists_files(self):
        _, out, _ = self.sh("find docs -maxdepth 1 -type f | sort")
        self.assertEqual(out.splitlines(), ["docs/none.md", "docs/日本語.md"])


class Projections(Fixture):
    def test_jq_projection_preserves_selected_fields(self):
        rc, out, _ = self.sh("jq -c '.[] | {id,name,note,tags}' data/ok.json")
        self.assertEqual(rc, 0)
        got = [json.loads(l) for l in out.splitlines()]
        self.assertEqual(got, [{k: r[k] for k in ("id", "name", "note", "tags")} for r in RECORDS])
        self.assertIsNone(got[0]["note"])
        self.assertEqual(got[2]["tags"], None)
        self.assertEqual(got[0]["name"], "Ñandú")

    def test_jq_missing_key_is_null_not_dropped(self):
        _, out, _ = self.sh("jq -c '.[] | {id,nope}' data/ok.json")
        self.assertTrue(all(json.loads(l)["nope"] is None for l in out.splitlines()))

    def test_jq_malformed_json_fails_loudly(self):
        rc, out, err = self.sh("jq -c '.[] | {id}' data/bad.json")
        self.assertNotEqual(rc, 0)
        self.assertIn("parse error", err)
        self.assertEqual(self.sh("set -o pipefail; jq -c . data/bad.json | head -n1")[0], rc)  # pipefail keeps it

    def test_sort_uniq_counts_equal_counter(self):
        _, out, _ = self.sh("sort words.txt | uniq -c")
        got = {m.group(2): int(m.group(1)) for m in (re.match(r"^\s*(\d+) (.*)$", l) for l in out.splitlines())}
        self.assertEqual(got, dict(collections.Counter(self.words())))
        _, top, _ = self.sh("sort words.txt | uniq -c | sort -rn | head -n1")
        self.assertEqual(top.split()[1], "b")

    def test_cut_awk_sort_agree(self):
        _, a, _ = self.sh("grep -rIn %s src | cut -d: -f1 | sort | uniq -c" % PAT)
        _, b, _ = self.sh("grep -rIc %s src" % PAT)
        self.assertEqual({l.split()[1]: int(l.split()[0]) for l in a.splitlines()}, {k: int(v) for k, v in (l.rsplit(":", 1) for l in b.splitlines()) if int(v)})


@unittest.skipUnless(shutil.which("rg"), "rg not installed")
class Rg(Fixture):
    def test_rg_l_equals_git_grep_l(self):
        _, a, _ = self.sh("rg -l %s | sort" % PAT)
        _, b, _ = self.sh("git grep -Il %s | sort" % PAT)
        self.assertEqual(a.split(), b.split())  # rg honours .gitignore and skips binaries by default

    def test_rg_exit_codes(self):
        self.assertEqual(self.sh("rg -q %s" % PAT)[0], 0)
        self.assertEqual(self.sh("rg -q absentpattern")[0], 1)
        self.assertEqual(self.sh("rg -q '(' ")[0], 2)


@unittest.skipUnless(shutil.which("fd") or shutil.which("fdfind"), "fd not installed")
class Fd(Fixture):
    def test_fd_lists_same_as_find_for_tracked(self):
        fd = shutil.which("fd") or shutil.which("fdfind")
        _, a, _ = self.sh("%s -t f -e md . docs | sort" % fd)
        self.assertEqual(a.split(), ["docs/none.md", "docs/日本語.md"])


@unittest.skipUnless(shutil.which("ast-grep") and "ast-grep" in subprocess.run(["ast-grep", "--version"], capture_output=True, text=True).stdout.lower() if shutil.which("ast-grep") else False, "ast-grep not installed")
class AstGrep(Fixture):
    def test_ast_grep_finds_assignment(self):
        rc, out, _ = self.sh("ast-grep run -p 'x = 1' -l python src --json=compact")
        self.assertEqual(rc, 0)
        self.assertEqual(len(json.loads(out)), 1)


if __name__ == "__main__":
    unittest.main()
