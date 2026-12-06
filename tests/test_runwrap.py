"""`aar run` (output wrapper), `aar raw show` and the efficiency counters (plugin/runtime/runwrap.py, aarlib.eff_bump)."""
import json, multiprocessing, os, re, selectors, shutil, signal, stat, subprocess, sys, tempfile, time, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
RUNTIME = os.path.join(HERE, "..", "plugin", "runtime")
AAR = os.path.join(HERE, "..", "plugin", "bin", "aar")
sys.path.insert(0, RUNTIME)
import aarlib as A  # noqa: E402
import runwrap  # noqa: E402

FOOTER = re.compile(r"\[aar run: exit=(\d+), (\d+)→(\d+) bytes, omitted (\d+) lines(?:, collapsed \d+ repeats)?(?:, cut \d+ chars from long lines)?(?:, stdout as [\w-]+(?: \([^)]*\))?)?(?:, stderr: \d+ lines \(\d+ shown\)(?:; [^\n]*?)?)?, raw: aar raw show ([0-9a-f]{12})\]")


def _bump(args):
    os.environ["AAR_HOME"] = args[0]
    for _ in range(args[1]):
        assert A.eff_bump("m", eligible=1, bytes_in=3)


class OptIn(unittest.TestCase):
    def test_run_refuses_unless_enabled_raw_show_still_works(self):
        home = tempfile.mkdtemp()
        env = {**os.environ, "AAR_HOME": home}
        env.pop("CLAUDE_PLUGIN_DATA", None)
        p = subprocess.run([sys.executable, AAR, "run", "--", "echo", "hi"], capture_output=True, text=True, env=env)
        self.assertEqual(p.returncode, 2)
        self.assertNotIn("hi", p.stdout)
        self.assertIn("aar config set run.enabled true", p.stderr)
        self.assertIn("SECURITY.md", p.stderr)
        p = subprocess.run([sys.executable, AAR, "raw", "show", "abcdef"], capture_output=True, text=True, env=env)
        self.assertNotIn("run.enabled", p.stderr)
        subprocess.run([sys.executable, AAR, "config", "set", "run.enabled", "true"], capture_output=True, env=env, check=True)
        p = subprocess.run([sys.executable, AAR, "run", "--", "echo", "hi"], capture_output=True, text=True, env=env)
        self.assertEqual((p.returncode, p.stdout.strip()), (0, "hi"))


class OptInScript(unittest.TestCase):
    def test_runwrap_script_is_gated_too(self):
        home = tempfile.mkdtemp()
        env = {**os.environ, "AAR_HOME": home}
        env.pop("CLAUDE_PLUGIN_DATA", None)
        p = subprocess.run([sys.executable, os.path.join(HERE, "..", "plugin", "runtime", "runwrap.py"), "--", "echo", "hi"], capture_output=True, text=True, env=env)
        self.assertEqual(p.returncode, 2)
        self.assertNotIn("hi", p.stdout)
        self.assertIn("run.enabled", p.stderr)


class Base(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.env = {**os.environ, "AAR_HOME": self.home}
        self.env.pop("CLAUDE_PLUGIN_DATA", None)
        with open(os.path.join(self.home, "config.json"), "w") as f:
            json.dump({"run": {"enabled": True}}, f)  # `aar run` is opt-in (run.enabled)

    def aar(self, *a, **kw):
        return subprocess.run([sys.executable, AAR, *a], capture_output=True, text=True, env=self.env, **kw)

    def run_sh(self, script, *opts):
        return self.aar("run", *opts, "--", "sh", "-c", script)

    def eff(self):
        with open(os.path.join(self.home, "eff.json")) as f:
            return json.load(f)


class Run(Base):
    def test_exit_codes_and_signals(self):
        for script, rc in (("exit 0", 0), ("exit 1", 1), ("exit 3", 3), ("kill -TERM $$", 143), ("kill -9 $$", 137), ("exit 255", 255)):
            self.assertEqual(self.run_sh(script).returncode, rc, script)
        p = self.aar("run", "--", "definitely-not-a-command-xyz")
        self.assertEqual(p.returncode, 127)
        self.assertEqual(self.aar("run").returncode, 2)
        self.assertEqual(self.aar("run", "--budget", "5", "--", "true").returncode, 2)

    def test_small_output_verbatim_on_same_streams(self):
        p = self.run_sh("echo out1; echo err1 >&2; printf 'no newline'; exit 4")
        self.assertEqual((p.returncode, p.stdout, p.stderr), (4, "out1\nno newline", "err1\n"))
        self.assertFalse(os.path.exists(os.path.join(self.home, "eff.json")))  # nothing to count below the budget
        self.assertFalse(os.path.exists(os.path.join(self.home, "raw")))

    def test_shell_string_pipeline(self):
        p = self.aar("run", "-c", "printf 'b\\na\\nb\\n' | sort | uniq -c; exit 2")
        self.assertEqual(p.returncode, 2)
        self.assertIn("1 a", p.stdout)
        self.assertIn("2 b", p.stdout)

    def test_error_deep_in_noise_is_kept_and_footer_is_honest(self):
        script = ("i=0; while [ $i -lt 3000 ]; do echo \"noise line $i\"; i=$((i+1)); done; "
                  "echo 'FATAL: disk exploded at src/mod.py:77' >&2; i=0; while [ $i -lt 3000 ]; do echo \"more noise $i\"; i=$((i+1)); done; echo 'Ran 9 tests'; exit 1")
        p = self.run_sh(script)
        self.assertEqual(p.returncode, 1)
        self.assertIn("[stderr] FATAL: disk exploded at src/mod.py:77", p.stdout)
        self.assertIn("Ran 9 tests", p.stdout)
        self.assertLessEqual(len(p.stdout.encode()), 8000)
        m = FOOTER.search(p.stdout)
        self.assertTrue(m, p.stdout[-300:])
        rc, x, y, omitted, rid = m.groups()
        self.assertEqual(rc, "1")
        self.assertEqual(int(y), len(p.stdout.encode()))
        self.assertGreater(int(x), 8000)
        self.assertEqual(int(omitted) + sum(1 for l in p.stdout.splitlines() if l.startswith(("noise", "more", "[stderr]", "Ran"))), 6002)
        raw = os.path.join(self.home, "raw", "run", rid + ".txt")
        self.assertEqual(stat.S_IMODE(os.stat(raw).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(os.path.dirname(raw)).st_mode), 0o700)
        with open(raw) as f:
            self.assertEqual(len(f.read().splitlines()), 6002)
        e = self.eff()["run"]
        self.assertEqual((e["eligible"], e["applied"]), (1, 1))
        self.assertEqual(e["bytes_in"], int(x))

    def test_stderr_arrival_order_is_preserved_and_tagged(self):
        script = "i=0; while [ $i -lt 400 ]; do echo \"o$i\"; sleep 0.002; echo \"e$i\" >&2; sleep 0.002; i=$((i+1)); done; exit 0"
        p = self.run_sh(script, "--budget", "800")
        seq = [l for l in p.stdout.splitlines() if re.match(r"(\[stderr\] e|o)\d+$", l)]
        n = [int(re.search(r"\d+", l).group()) for l in seq]
        self.assertEqual(n, sorted(n))
        self.assertTrue(any(l.startswith("[stderr] e") for l in seq))
        raw = [l for l in self.aar("raw", "show", FOOTER.search(p.stdout).group(5)).stdout.splitlines()]
        self.assertEqual(raw[:4], ["o0", "[stderr] e0", "o1", "[stderr] e1"])  # arrival order in the stored transcript

    def test_repeats_are_collapsed(self):
        p = self.run_sh("i=0; while [ $i -lt 2000 ]; do echo same; i=$((i+1)); done; echo end", "--budget", "1000")
        self.assertIn("same  [x2000]", p.stdout)
        self.assertIn("collapsed 1999 repeats", p.stdout)
        self.assertIn("end", p.stdout)

    def test_budget_overflow_is_stated_never_silent(self):
        p = self.run_sh("i=0; while [ $i -lt 3000 ]; do echo \"ERROR number $i failed badly\"; i=$((i+1)); done; exit 2", "--budget", "3000")
        self.assertEqual(p.returncode, 2)
        self.assertLessEqual(len(p.stdout.encode()), 3000)
        m = re.search(r"ERROR LINES EXCEED BUDGET: showing (\d+) of 3000 error lines", p.stdout)
        self.assertTrue(m, p.stdout[-400:])
        shown = sum(1 for l in p.stdout.splitlines() if l.startswith("ERROR number"))
        self.assertEqual(shown, int(m.group(1)))
        self.assertIn("ERROR number 0 ", p.stdout)
        self.assertIn("ERROR number 2999 ", p.stdout)  # both ends survive
        rid = FOOTER.search(p.stdout).group(5)
        self.assertEqual(len(self.aar("raw", "show", rid, "--grep", "ERROR").stdout.splitlines()), 3000)

    def test_long_error_line_is_truncated_visibly(self):
        p = self.run_sh("i=0; while [ $i -lt 1500 ]; do echo ok; echo n$i; i=$((i+1)); done; python3 -c \"print('error: ' + 'x' * 5000)\"", "--budget", "3000")
        self.assertRegex(p.stdout, r"error: x+…\[\+\d+ chars\]")
        self.assertRegex(p.stdout, r"cut 4\d\d\d chars from long lines")  # the footer counts what was cut

    def test_json_stdout_uses_serialize(self):
        rows = [{"id": i, "name": "user %d" % i, "ok": i % 2 == 0, "score": i * 1.5, "note": None} for i in range(120)]
        p = self.run_sh("cat <<'EOF'\n%s\nEOF" % json.dumps(rows, indent=2))
        self.assertEqual(p.returncode, 0)
        self.assertIn("stdout as toon", p.stdout)
        self.assertIn("[aar fmt: TOON", p.stdout)
        self.assertIn("[120]{id,name,ok,score,note}:", p.stdout)
        self.assertLessEqual(len(p.stdout.encode()), 8000)

    def test_json_that_fits_is_one_whole_line_and_footer_says_so(self):
        obj = {"items": [{"id": i, "tags": ["a", "b"], "meta": {"x": i}} for i in range(150)]}
        p = self.run_sh("cat <<'EOF'\n%s\nEOF" % json.dumps(obj, indent=2))
        self.assertIn("stdout as json-min", p.stdout)
        self.assertIn("omitted 0 lines", p.stdout)
        self.assertEqual(json.loads(p.stdout.split("\n")[0]), obj)  # not cut at the 400-char line limit

    def test_json_too_big_for_budget_is_compacted_from_original_lines(self):
        obj = {"items": [{"id": i, "tags": ["a", "b"], "meta": {"x": i}} for i in range(600)]}
        p = self.run_sh("cat <<'EOF'\n%s\nEOF" % json.dumps(obj, indent=2))
        self.assertNotIn("stdout as", p.stdout)
        self.assertLessEqual(len(p.stdout.encode()), 8000)
        m = FOOTER.search(p.stdout)
        self.assertGreater(int(m.group(4)), 1000)  # honest: most lines omitted, not "omitted 0"
        self.assertTrue(all(len(l) < 420 for l in p.stdout.splitlines()))

    def test_capture_drains_pipes_after_the_command_exited(self):
        class Slow(selectors.DefaultSelector):
            first = True

            def select(self, timeout=None):
                if Slow.first:  # the command exits and writes while the loop sleeps: nothing "ready" was seen, poll() says it is gone
                    Slow.first = False
                    time.sleep(0.6)
                    return []
                return super().select(timeout)

        with mock.patch.object(runwrap.selectors, "DefaultSelector", Slow):
            cap = runwrap.Cap(1 << 20, 50)
            rc = runwrap.capture(["sh", "-c", "printf last-bytes; printf last-err >&2; exit 7"], cap)
        chunks = cap.chunks
        self.assertEqual(rc, 7)
        self.assertEqual(b"".join(d for s, d in chunks if s == 0), b"last-bytes")
        self.assertEqual(b"".join(d for s, d in chunks if s == 1), b"last-err")

    def test_narrow_stdout_encoding_never_swallows_output(self):
        env = {**self.env, "PYTHONIOENCODING": "ascii"}
        p = subprocess.run([sys.executable, AAR, "run", "--", "sh", "-c", "i=0; while [ $i -lt 1500 ]; do echo \"línea ñandú $i\"; i=$((i+1)); done; exit 3"],
                           capture_output=True, env=env)
        self.assertEqual(p.returncode, 3)
        self.assertIn(b"aar run:", p.stdout)
        self.assertIn("línea ñandú 0".encode(), p.stdout)

    def _spawn_with_background_child(self):
        pidf = os.path.join(self.home, "pid")
        p = subprocess.Popen([sys.executable, AAR, "run", "--", "sh", "-c", "sleep 60 & echo $! > '%s'; wait" % pidf], env=self.env,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)  # the wrapper leads its own group, as under Claude Code
        self.addCleanup(lambda: p.poll() is None and os.killpg(p.pid, signal.SIGKILL))
        end = time.time() + 10
        while time.time() < end and not (os.path.exists(pidf) and open(pidf).read().strip()):
            time.sleep(0.05)
        child = int(open(pidf).read())

        def alive():
            try:
                with open("/proc/%d/stat" % child) as f:
                    return f.read().rsplit(")", 1)[1].split()[0] != "Z"
            except OSError:
                return False

        self.addCleanup(lambda: alive() and os.kill(child, signal.SIGKILL))
        return p, alive

    def test_group_sigkill_reaches_the_command_and_its_children(self):
        p, alive = self._spawn_with_background_child()
        os.killpg(p.pid, signal.SIGKILL)  # what the parent does on a timeout: the command must be in the wrapper's group
        p.communicate(timeout=15)
        time.sleep(0.3)
        self.assertFalse(alive(), "the background child of the command survived a group SIGKILL")

    def test_signal_to_the_wrapper_alone_is_forwarded_to_the_command(self):
        p = subprocess.Popen([sys.executable, AAR, "run", "--", "sleep", "60"], env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        time.sleep(0.8)
        p.send_signal(signal.SIGTERM)
        p.communicate(timeout=15)
        self.assertEqual(p.returncode, 143)

    def test_sigint_to_the_wrapper_alone_stops_the_command_and_exits_130(self):
        pidf = os.path.join(self.home, "child.pid")
        code = "import signal,time,os\nsignal.signal(signal.SIGINT, signal.SIG_IGN)\nprint('started', flush=True)\nopen(%r,'w').write(str(os.getpid()))\ntime.sleep(60)" % pidf
        p = subprocess.Popen([sys.executable, AAR, "run", "--", sys.executable, "-c", code], env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        time.sleep(1.0)
        p.send_signal(signal.SIGINT)
        try:
            out, _ = p.communicate(timeout=15)
        except subprocess.TimeoutExpired:
            p.kill()
            self.fail("wrapper did not stop on SIGINT")
        finally:
            try:
                pid = int(open(pidf).read())
            except (OSError, ValueError):
                pid = None
        time.sleep(0.3)
        try:
            alive = pid is not None and (os.kill(pid, 0) or True)
        except OSError:
            alive = False
        if alive:
            os.kill(pid, signal.SIGKILL)
        self.assertFalse(alive, "the command was orphaned")
        self.assertEqual(p.returncode, 130)
        self.assertIn("started", out)

    # ---- process lifecycle: real subprocesses, unique sleep durations as markers, always cleaned up ----
    def _marker(self):
        m = "3%d.%d" % (os.getpid(), int(time.time() * 1000) % 100000)
        self.addCleanup(subprocess.run, ["pkill", "-KILL", "-f", "sleep " + m])
        return m

    def _count(self, m):
        return subprocess.run(["pgrep", "-fc", "sleep " + m], capture_output=True, text=True).stdout.strip()

    def _wrapper(self, m, *pre, tmo=None):
        """aar run -- sh -c 'sleep M & sleep M' in its own session (so a group signal cannot hit the test runner)."""
        cmd = (["timeout", *tmo] if tmo else []) + [sys.executable, AAR, "run", *pre, "--", "sh", "-c", "sleep $1 & sleep $1", "x", m]
        p = subprocess.Popen(cmd, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
        self.addCleanup(lambda: p.poll() is None and os.killpg(p.pid, signal.SIGKILL))
        for _ in range(100):
            if self._count(m) == "2":
                return p
            time.sleep(0.05)
        self.fail("sleepers did not start")

    def test_group_signals_leave_no_orphans_and_exit_128_plus_sig(self):
        for sg in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            m = self._marker()
            p = self._wrapper(m)
            os.killpg(p.pid, sg)  # what a terminal or a supervisor sends: the command shares the wrapper's group
            p.communicate(timeout=15)
            self.assertEqual(p.returncode, 128 + sg, sg)
            # a non-interactive shell starts `cmd &` with SIGINT ignored (POSIX), so one sleeper survives a group SIGINT with or without aar
            self.assertEqual(self._count(m), "1" if sg == signal.SIGINT else "0", f"orphans after group {sg.name}")

    def test_coreutils_timeout_around_the_wrapper_leaves_no_orphans(self):
        m = self._marker()
        p = self._wrapper(m, tmo=["1"])  # timeout signals its own group: wrapper, shell and sleeps
        p.communicate(timeout=15)
        self.assertEqual(p.returncode, 124)
        self.assertEqual(self._count(m), "0")
        m = self._marker()
        p = self._wrapper(m, tmo=["-s", "KILL", "1"])
        p.communicate(timeout=15)
        self.assertEqual(p.returncode, -signal.SIGKILL)  # Popen reports a signal death as -N
        self.assertEqual(self._count(m), "0")

    def test_signal_to_the_wrapper_alone_stops_the_command_but_grandchildren_are_accepted_orphans(self):
        # Accepted limit (commit f90d53c: the command stays in the caller's group, the wrapper signals only its pid): a SIGTERM/SIGINT
        # sent to the wrapper pid alone ends the shell, not the background sleeps it started; SIGKILL of the wrapper does not forward at all.
        for sg, rc in ((signal.SIGTERM, 143), (signal.SIGINT, 130)):
            m = self._marker()
            p = self._wrapper(m)
            p.send_signal(sg)
            p.communicate(timeout=15)
            self.assertEqual(p.returncode, rc)
            os.system("pkill -KILL -f 'sleep %s'" % m)

    def test_killing_the_wrapper_mid_stream_leaves_only_a_prunable_tmp(self):
        with open(os.path.join(self.home, "config.json"), "w") as f:
            json.dump({"run": {"enabled": True}, "output_filter": {"raw_max_mb": 1}}, f)
        code = "import sys\nwhile True: sys.stdout.write('x' * 99 + '\\n'); sys.stdout.flush()"
        sd = os.path.join(self.home, "raw", "run")
        for sg in (signal.SIGTERM, signal.SIGINT):  # child dies with the group; the wrapper still finishes, summarizes and removes its tmp
            p = subprocess.Popen([sys.executable, AAR, "run", "--budget", "3000", "--", sys.executable, "-c", code], env=self.env,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
            self.addCleanup(lambda p=p: p.poll() is None and os.killpg(p.pid, signal.SIGKILL))
            for _ in range(200):  # spill starts after ~4 MB
                if os.path.isdir(sd) and any(f.startswith(".stream.") for f in os.listdir(sd)):
                    break
                time.sleep(0.05)
            os.killpg(p.pid, sg)
            out, _ = p.communicate(timeout=30)
            self.assertEqual(p.returncode, 128 + sg)
            self.assertIn(b"[aar run: exit=%d" % (128 + sg), out)
            self.assertEqual([f for f in os.listdir(sd) if f.startswith(".stream.")], [], sg)

    def test_error_count_shown_uses_the_same_verdict_as_the_total(self):
        gen = [sys.executable, "-c", "import sys\nfor i in range(40000): print('filler line %d padding padding padding' % i)\n"
               "for i in range(3): print('x' * 1500 + ' error %d' % i)\nsys.exit(1)"]
        with mock.patch.object(runwrap, "MEM_MAX", 1 << 20):
            rc, out = self._run_inproc(gen, "--budget", "20000")
        self.assertEqual(rc, 1)
        self.assertNotIn("ERROR LINES EXCEED BUDGET", out)

    def test_stream_dotfile_tmp_is_pruned_only_when_its_owner_is_gone(self):
        sd = os.path.join(self.home, "raw", "run")
        os.makedirs(sd)
        dead = subprocess.Popen([sys.executable, "-c", "pass"])
        dead.wait()
        gone, live, fin = (os.path.join(sd, n) for n in (".stream.%d.tmp" % dead.pid, ".stream.%d.tmp" % os.getpid(), "a.txt"))
        for f in (gone, live, fin):
            open(f, "w").write("x")
        os.utime(live, (time.time() - 7200, time.time() - 7200))  # old but its owner is alive: kept
        tmp = os.path.join(sd, "t.tmp")
        open(tmp, "w").write("x")
        A.adopt_raw(tmp, os.path.join(sd, "b.txt"), 10, 30)
        self.assertFalse(os.path.exists(gone))  # new but its owner is dead: removed
        self.assertTrue(os.path.exists(live))

    def test_options_after_the_shell_string_are_parsed_or_rejected(self):
        p = self.aar("run", "-c", "seq 1 3000; exit 4", "--budget", "500")
        self.assertEqual(p.returncode, 4)
        self.assertLess(len(p.stdout), 700)
        self.assertEqual(self.aar("run", "-c", "echo hi", "--raw").stdout, "hi\n")
        p = self.aar("run", "-c", "echo hi", "--budgt", "5")
        self.assertEqual(p.returncode, 2)
        self.assertIn("unknown option", p.stderr)
        self.assertEqual(self.aar("run", "-c", 'echo "$1"', "x", "arg1").stdout, "arg1\n")  # non-options are the shell's $0, $1

    def _run_inproc(self, cmd, *opts):
        import contextlib, io
        out = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")
        with mock.patch.dict(os.environ, {"AAR_HOME": self.home}), contextlib.redirect_stdout(out):
            rc = runwrap.main([*opts, "--"] + cmd)
        out.flush()
        return rc, out.buffer.getvalue().decode()

    GEN = [sys.executable, "-c", "import sys\nfor i in range(100000):\n    print('line %d of the stream, padding padding padding' % i)\n"
           "    if i == 60000: print('error: deep failure', file=sys.stderr)\n    if i == 70000: print('FAILED something')\nsys.exit(3)"]

    def test_output_beyond_the_memory_cap_is_streamed_and_bounded(self):
        import tracemalloc
        tracemalloc.start()
        with mock.patch.object(runwrap, "MEM_MAX", 1 << 20):
            rc, out = self._run_inproc(self.GEN, "--budget", "3000")
        peak = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
        self.assertEqual(rc, 3)
        self.assertLess(peak, 3 << 20, "in-memory capture is not bounded by the cap")  # the output is ~5 MB
        self.assertLess(len(out.encode()), 3500)
        self.assertIn("line 0 of the stream", out)
        self.assertIn("line 99999 of the stream", out)
        self.assertIn("[stderr] error: deep failure", out)
        self.assertIn("FAILED something", out)
        m = FOOTER.search(out)
        self.assertTrue(m, out)
        self.assertEqual(m.group(1), "3")
        rid = m.group(5)
        raw = self.aar("raw", "show", rid, "--grep", "deep failure").stdout
        self.assertRegex(raw.strip(), r"^\d+:\[stderr\] error: deep failure$")  # the stored copy is complete: 100000 lines + 2 extra
        self.assertEqual(self.aar("raw", "show", rid, "--lines", "100002-").stdout.strip(), "line 99999 of the stream, padding padding padding")
        self.assertEqual(os.listdir(os.path.join(self.home, "raw", "run")), [rid + ".txt"])  # no temp file left behind

    def test_streamed_output_with_no_raw_copy_says_so_and_never_replays(self):
        with open(os.path.join(self.home, "config.json"), "w") as f:
            json.dump({"run": {"enabled": True}, "output_filter": {"raw_max_mb": 1}}, f)  # memory cap 4 MB, raw cap 1 MB: the ~5 MB output exceeds both
        rc, out = self._run_inproc(self.GEN, "--budget", "3000")
        self.assertEqual(rc, 3)
        self.assertLess(len(out.encode()), 3500)
        self.assertIn("raw not stored", out)
        self.assertNotIn("aar raw show", out)
        self.assertIn("[stderr] error: deep failure", out)
        self.assertFalse(os.path.exists(os.path.join(self.home, "raw", "run")) and os.listdir(os.path.join(self.home, "raw", "run")))

    def test_unstorable_large_output_is_compacted_not_replayed(self):
        with open(os.path.join(self.home, "raw"), "w") as f:
            f.write("a file where the raw dir should be")
        p = self.run_sh("i=0; while [ $i -lt 40000 ]; do echo \"line $i of padding padding padding padding\"; i=$((i+1)); done")
        self.assertLess(len(p.stdout), 9000)
        self.assertIn("raw not stored", p.stdout)

    def test_raw_flag_passes_everything_through(self):
        p = self.run_sh("i=0; while [ $i -lt 3000 ]; do echo \"line $i\"; i=$((i+1)); done; exit 5", "--raw")
        self.assertEqual(p.returncode, 5)
        self.assertEqual(len(p.stdout.splitlines()), 3000)
        self.assertNotIn("aar run:", p.stdout)

    def test_raw_store_failure_falls_back_to_verbatim(self):
        with open(os.path.join(self.home, "raw"), "w") as f:
            f.write("a file where the raw dir should be")
        p = self.run_sh("i=0; while [ $i -lt 3000 ]; do echo \"line $i\"; i=$((i+1)); done; exit 6")
        self.assertEqual(p.returncode, 6)
        self.assertEqual(len(p.stdout.splitlines()), 3000)
        self.assertEqual(self.eff()["run"]["fallback"], 1)

    def test_budget_from_config(self):
        with open(os.path.join(self.home, "config.json"), "w") as f:
            json.dump({"run": {"enabled": True, "budget": 600}}, f)
        p = self.run_sh("i=0; while [ $i -lt 100 ]; do echo \"line number $i\"; i=$((i+1)); done")
        self.assertIn("aar run:", p.stdout)

    def test_stderr_always_kept_s5b_shape(self):
        gen = os.path.join(self.home, "gen.py")
        shutil.copy(os.path.join(HERE, "..", "benchmarks", "smoke", "gen_s5.py"), gen)
        p = self.aar("run", "--", sys.executable, gen, "fail")
        self.assertEqual(p.returncode, 3)
        self.assertIn("ERROR-SENTINEL-7", p.stdout)
        self.assertIn("[stderr] STDERR-SENTINEL-9", p.stdout)
        self.assertIn("stderr: 1 lines (1 shown)", p.stdout)

    def test_stderr_over_budget_is_bounded_and_reported(self):
        p = self.run_sh("for i in $(seq 1 400); do echo \"quiet stderr $i\" >&2; echo \"out $i\"; done", "--budget", "2000")
        self.assertLessEqual(len(p.stdout.encode()), 2000)
        self.assertIn("[stderr] quiet stderr 1\n", p.stdout)
        self.assertIn("[stderr] quiet stderr 400", p.stdout)
        m = re.search(r"stderr: 400 lines \((\d+) shown\)", p.stdout)
        self.assertTrue(m and 0 < int(m.group(1)) < 400, p.stdout[-600:])
        self.assertIn("--grep '^\\[stderr\\]'", p.stdout)
        rid = re.search(r"raw show ([0-9a-f]{12})", p.stdout).group(1)
        g = self.aar("raw", "show", rid, "--grep", r"^\[stderr\]")
        self.assertEqual(len(g.stdout.splitlines()), 400)

    def test_json_uniform_array_goes_through_toon(self):
        rows = [{"id": i, "name": f"record-{i:04d}", "status": "active", "score": i * 1.5} for i in range(240)]
        p = self.run_sh("cat <<'EOF'\n" + json.dumps(rows, indent=2) + "\nEOF", "--budget", "8000")
        self.assertIn("stdout as toon", p.stdout)
        self.assertNotIn('"record-0001"', p.stdout)

    def test_toon_tabular_over_budget_is_row_view(self):
        gen = os.path.join(self.home, "gen.py")
        shutil.copy(os.path.join(HERE, "..", "benchmarks", "smoke", "gen_s5.py"), gen)
        p = self.aar("run", "--", sys.executable, gen, "ok")
        self.assertLessEqual(len(p.stdout.encode()), 8000)
        self.assertIn("[240]{id,name,status,region,score,enabled,owner}:", p.stdout)
        m = re.search(r"… rows (\d+)-(\d+) of 240 omitted \(aar raw show ([0-9a-f]{12})\) …", p.stdout)
        self.assertTrue(m, p.stdout[-700:])
        lo, hi = int(m.group(1)), int(m.group(2))
        self.assertIn(f"  0,record-0000,active,eu-west,0.0,true,team-0\n", p.stdout)
        self.assertRegex(p.stdout, r"\n  239,record-0239,")
        self.assertRegex(p.stdout, rf"\n  {lo - 2},record-")  # last head row precedes the marker
        self.assertRegex(p.stdout, rf"\n  {hi},record-")
        self.assertNotIn(f"\n  {lo + 5},record-", p.stdout)
        self.assertRegex(p.stdout, rf"stdout as toon \(rows {lo - 1 + 240 - hi} of 240 shown; view, not lossless\)")

    def test_non_tabular_large_json_keeps_raw_path(self):
        doc = {"items": [{"id": i, "tags": ["a", "b"], "n": {"x": i}} for i in range(400)]}
        p = self.run_sh("cat <<'EOF'\n" + json.dumps(doc, indent=2) + "\nEOF", "--budget", "3000")
        self.assertNotIn("view, not lossless", p.stdout)


class Raw(Base):
    def make(self):
        p = self.run_sh("i=0; while [ $i -lt 1000 ]; do echo \"row $i needle$((i % 100))\"; i=$((i+1)); done")
        return FOOTER.search(p.stdout).group(5)

    def test_show_lines_grep_and_counter(self):
        rid = self.make()
        self.assertEqual(self.aar("raw", "show", rid, "--lines", "3-4").stdout, "row 2 needle2\nrow 3 needle3\n")
        self.assertEqual(self.aar("raw", "show", rid, "--lines", "1000-").stdout, "row 999 needle99\n")
        self.assertEqual(self.aar("raw", "show", rid, "--lines", "-2").stdout, "row 0 needle0\nrow 1 needle1\n")
        self.assertEqual(self.aar("raw", "show", rid, "--lines", "5").stdout, "row 4 needle4\n")
        self.assertEqual(self.aar("raw", "show", rid, "--grep", r"needle5$").stdout.splitlines()[:2], ["6:row 5 needle5", "106:row 105 needle5"])
        self.assertEqual(self.aar("raw", "show", rid[:8], "--lines", "1-1").stdout, "row 0 needle0\n")
        self.assertEqual(len(self.aar("raw", "show", rid).stdout.splitlines()), 1000)
        self.assertEqual(self.eff()["run"]["recovered"], 1)  # eight shows of one stored copy are one recovery
        rid2 = FOOTER.search(self.run_sh("i=0; while [ $i -lt 1000 ]; do echo \"other $i\"; i=$((i+1)); done").stdout).group(5)
        self.aar("raw", "show", rid2, "--lines", "1-2")
        self.aar("raw", "show", rid2, "--lines", "1-2")
        self.assertEqual(self.eff()["run"]["recovered"], 2)

    def test_line_numbers_split_on_newline_only(self):
        p = self.run_sh("i=0; while [ $i -lt 300 ]; do printf 'row\\fx\\vy %d\\n' $i; i=$((i+1)); done; echo needle", "--budget", "1000")
        rid = FOOTER.search(p.stdout).group(5)
        self.assertEqual(self.aar("raw", "show", rid, "--grep", "needle").stdout, "301:needle\n")
        self.assertEqual(self.aar("raw", "show", rid, "--lines", "301-").stdout, "needle\n")
        self.assertEqual(self.aar("raw", "show", rid, "--lines", "2").stdout, "row\fx\vy 1\n")

    def test_bad_ids_and_traversal_rejected(self):
        rid = self.make()
        secret = os.path.join(self.home, "secret.txt")
        with open(secret, "w") as f:
            f.write("TOPSECRET")
        for bad in ("../secret", "../../etc/passwd", "run/" + rid, rid + "/../../secret", "", "ABCDEF123456", "zz", "12345", "*", "[0-9a-f]*", ".."):
            p = self.aar("raw", "show", bad)
            self.assertNotEqual(p.returncode, 0, repr(bad))
            self.assertNotIn("TOPSECRET", p.stdout)
        # a symlink inside the raw store pointing outside it is never followed
        os.symlink(secret, os.path.join(self.home, "raw", "run", "deadbeef0001.txt"))
        p = self.aar("raw", "show", "deadbeef0001")
        self.assertEqual(p.returncode, 1)
        self.assertNotIn("TOPSECRET", p.stdout)

    def test_unknown_id_and_bad_args(self):
        self.assertEqual(self.aar("raw", "show", "abcdef123456").returncode, 1)
        rid = self.make()
        self.assertEqual(self.aar("raw", "show", rid, "--lines", "x-y").returncode, 2)
        self.assertEqual(self.aar("raw", "show", rid, "--grep", "(").returncode, 2)


class Eff(Base):
    def test_concurrent_bumps_are_exact(self):
        with multiprocessing.Pool(6) as pool:
            pool.map(_bump, [(self.home, 25)] * 6)
        self.assertEqual(self.eff()["m"], {"eligible": 150, "bytes_in": 450})

    def test_hook_path_gives_up_on_a_held_lock_quickly(self):
        os.environ["AAR_HOME"] = self.home
        self.addCleanup(os.environ.pop, "AAR_HOME", None)
        held = A.FileLock(os.path.join(self.home, "eff.json.lock"), timeout=1.0).acquire()
        self.addCleanup(held.release)
        self.assertTrue(held.locked)
        t = time.time()
        self.assertFalse(A.eff_bump("m", lock_s=0.2, eligible=1))
        self.assertLess(time.time() - t, 1.0)
        self.assertFalse(os.path.exists(os.path.join(self.home, "eff.json")))

    def test_hook_call_sites_use_the_short_lock(self):
        with open(os.path.join(os.path.dirname(AAR), "..", "runtime", "aar_hook.py")) as f:
            src = f.read()
        self.assertEqual(len(re.findall(r"eff_bump\(|bump\(\"coach\"", src)), len(re.findall(r"(?:eff_bump\(\"output_filter\"|bump\(\"coach\"), lock_s=0\.2", src)))

    def test_metrics_caps_recovered_at_applied(self):
        with open(os.path.join(self.home, "eff.json"), "w") as f:
            json.dump({"run": {"applied": 5, "recovered": 50}, "_seen": {"run:abc": 1}}, f)
        j = json.loads(self.aar("metrics", "--efficiency", "--json").stdout)
        self.assertIn("recovered 5 of 5 applications (100%)", j["run"]["verdict"])
        self.assertNotIn("_seen", j)

    def test_once_key_counts_a_single_time_and_keeps_seen_bounded(self):
        os.environ["AAR_HOME"] = self.home
        for _ in range(3):
            A.eff_bump("run", once="k1", recovered=1)
        A.eff_bump("run", once="k2", recovered=1)
        self.assertEqual(self.eff()["run"], {"recovered": 2})
        for i in range(520):
            A.eff_bump("run", once="n%d" % i, recovered=1)
        self.assertLessEqual(len(self.eff()["_seen"]), 500)

    def test_corrupt_file_and_unknown_keys(self):
        with open(os.path.join(self.home, "eff.json"), "w") as f:
            f.write("{not json")
        os.environ["AAR_HOME"] = self.home
        self.assertTrue(A.eff_bump("x", applied=2, nonsense=5, errors=0))
        self.assertEqual(self.eff(), {"x": {"applied": 2}})


if __name__ == "__main__":
    unittest.main()
