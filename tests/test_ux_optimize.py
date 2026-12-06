"""aar ux optimize/restore: scan, token-bound preview/apply, restore list. Temp config dir, project and AAR_HOME only."""
import contextlib, hashlib, io, json, os, shutil, subprocess, sys, tempfile, time, unittest

RUNTIME = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "plugin", "runtime")
sys.path.insert(0, RUNTIME)
import aarlib as A  # noqa: E402
import doctor as D  # noqa: E402
import profiles as P  # noqa: E402
import ux  # noqa: E402
import ux_optimize as UO  # noqa: E402
from test_profiles import skill  # noqa: E402

# description tokens (chars/4) per plugin: the four unused ones sum to 2341, everything to 4996
PLUGINS = {"pr-review-toolkit": 1566, "modern-web-guidance": 428, "antislop": 304, "code-simplifier": 43,
           "used": 2000, "sec-security": 300, "aar": 255, "opaque": 100}
UNUSED = ("pr-review-toolkit", "modern-web-guidance", "antislop", "code-simplifier")


def sha_file(p):
    return hashlib.sha256(open(p, "rb").read()).hexdigest() if os.path.exists(p) else "absent"


def tree_hash(root):
    return {os.path.relpath(os.path.join(d, f), root): sha_file(os.path.join(d, f)) for d, _, fs in os.walk(root) for f in fs}


class Base(unittest.TestCase):
    TRANSCRIPTS = 6

    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.cfg, self.proj, self.home = (os.path.join(self.root, n) for n in ("cfg", "project", "home"))
        for d in (self.cfg, self.proj, self.home):
            os.makedirs(d)
        self.old = dict(os.environ)
        os.environ["CLAUDE_CONFIG_DIR"], os.environ["AAR_HOME"] = self.cfg, os.path.join(self.home, "aar")
        os.environ.pop("AAR_PROJECTS", None)
        inst, ep = {}, {}
        for n, tok in PLUGINS.items():
            ip = os.path.join(self.cfg, "plugins", "cache", "m", n, "1")
            left, i = tok * 4, 0
            while left > 0:
                c = min(left, 1500)
                skill(ip, f"{n}-s{i}", "x" * c)
                left -= c
                i += 1
            if n == "opaque":
                os.makedirs(ip, exist_ok=True)
                open(os.path.join(ip, ".mcp.json"), "w").write("{}")
            inst[n + "@m"] = [{"scope": "user", "installPath": ip}]
            ep[n + "@m"] = True
        json.dump({"enabledPlugins": ep, "theme": "dark"}, open(os.path.join(self.cfg, "settings.json"), "w"))
        json.dump({"version": 2, "plugins": inst}, open(os.path.join(self.cfg, "plugins", "installed_plugins.json"), "w"))
        self.global_settings = os.path.join(self.cfg, "settings.json")
        self.global_sha = sha_file(self.global_settings)
        self.local = os.path.join(self.proj, ".claude", "settings.local.json")
        self.transcripts(self.TRANSCRIPTS)

    def transcripts(self, n, proj=None):
        pd = os.path.join(self.cfg, "projects", D.slug(os.path.abspath(proj or self.proj)))
        os.makedirs(pd, exist_ok=True)
        for i in range(n):
            with open(os.path.join(pd, f"s{i}.jsonl"), "w") as f:
                f.write(json.dumps({"message": {"content": [{"type": "tool_use", "name": "Skill", "input": {"skill": "used:used-s0"}}]}}) + "\n")

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.old)
        shutil.rmtree(self.root, ignore_errors=True)

    def ux(self, *args, proj=None):
        o, e = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(o), contextlib.redirect_stderr(e):
            rc = ux.main(list(args) + ["--project", proj or self.proj, "--json", "--lang", "en"])
        try:
            return rc, json.loads(o.getvalue() or "null"), e.getvalue()
        except ValueError:
            self.fail(f"not json: {o.getvalue()!r} {e.getvalue()!r}")

    def scan(self, *extra, **kw):
        rc, out, _ = self.ux("optimize", "scan", *extra, **kw)
        self.assertEqual(rc, 0)
        return out

    def cid(self, scan, name):
        return next(c["id"] for c in scan["components"] if c["name"].split("@")[0] == name)

    def preview(self, names, scan=None):
        scan = scan or self.scan()
        rc, out, err = self.pv([self.cid(scan, n) for n in names], scan)
        self.assertEqual(rc, 0, out)
        return out

    def pv(self, ids, scan=None, proj=None):
        scan = scan or self.scan(proj=proj)
        return self.ux("optimize", "preview", "--scan-sha", scan["scan_sha"], "--select", *ids, proj=proj)

    def write_local(self, text):
        os.makedirs(os.path.dirname(self.local), exist_ok=True)
        open(self.local, "w").write(text)


class ScanTests(Base):
    def test_scan_shape_and_totals(self):
        s = self.scan()
        self.assertEqual((s["sessions"], s["min_sessions"], s["enough"]), (6, D.MIN_SESSIONS, True))
        self.assertEqual(s["totals"]["description_tokens_est"], 4996)
        self.assertEqual([c["id"] for c in s["components"]][:3], ["c1", "c2", "c3"])
        c = next(c for c in s["components"] if c["name"].startswith("antislop"))
        self.assertEqual((c["type"], c["class"], c["preselected"], c["actions"], c["label"]), ("plugin", "RECOMMENDED", True, ["disable"], "ESTIMATE"))
        self.assertFalse(s["project"]["worktree"])

    def test_scan_insufficient_sample_candidates_not_preselected(self):
        shutil.rmtree(os.path.join(self.cfg, "projects"))
        self.transcripts(2)
        s = self.scan()
        c = next(c for c in s["components"] if c["name"].startswith("antislop"))
        self.assertEqual((s["enough"], c["class"], c["preselected"]), (False, "CANDIDATE", False))
        rc, p, _ = self.pv([c["id"]])
        self.assertEqual(rc, 0)
        self.assertTrue(p["warnings"])

    def test_scan_protects_aar_security_opaque_claudemd(self):
        open(os.path.join(self.proj, "CLAUDE.md"), "w").write("We require the Antislop workflow here.\n")
        s = self.scan()
        by = {c["name"].split("@")[0]: c for c in s["components"]}
        for n in ("aar", "sec-security", "opaque", "antislop"):
            self.assertEqual(by[n]["class"], "PROTECTED", n)
            self.assertFalse(by[n]["preselected"])
        self.assertEqual(by["modern-web-guidance"]["class"], "RECOMMENDED")

    def test_scan_in_use(self):
        c = next(c for c in self.scan()["components"] if c["name"].startswith("used@"))
        self.assertEqual((c["class"], c["actions"] and c["actions"][0]), ("IN_USE", "disable"))
        self.assertGreater(c["uses"], 0)

    def test_scan_type_filter(self):
        skill(self.cfg, "lonely", "y" * 400)
        s = self.scan("--type", "skill")
        self.assertEqual({c["type"] for c in s["components"]}, {"skill"})
        self.assertEqual([c["name"] for c in s["components"]], ["lonely"])
        self.assertEqual({c["type"] for c in self.scan("--type", "plugin")["components"]}, {"plugin"})
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.ux("optimize", "scan", "--type", "bogus")

    def test_user_skill_has_skill_actions(self):
        skill(self.cfg, "lonely", "y" * 400)
        c = next(c for c in self.scan()["components"] if c["name"] == "lonely")
        self.assertEqual((c["class"], c["actions"]), ("RECOMMENDED", ["name-only", "user-invocable-only", "off"]))


class PreviewTests(Base):
    def test_preview_rejects_protected_unknown_and_garbage_ids(self):
        s = self.scan()
        before = set(os.listdir(os.path.join(A.aar_home(), "ux", "plans"))) if os.path.isdir(os.path.join(A.aar_home(), "ux", "plans")) else set()
        for bad in (self.cid(s, "aar"), self.cid(s, "used"), "c999", "antislop", "c1;rm -rf", "../x", "c1:evil"):
            rc, out, _ = self.pv([bad], s)
            self.assertEqual(rc, 2, bad)
            self.assertIn("error", out)
        after = set(os.listdir(os.path.join(A.aar_home(), "ux", "plans"))) if os.path.isdir(os.path.join(A.aar_home(), "ux", "plans")) else set()
        self.assertEqual(before, after)
        self.assertFalse(os.path.exists(self.local))

    def test_preview_estimate_matches_example(self):
        p = self.preview(UNUSED)
        e = p["estimate"]
        self.assertEqual((e["before"], e["removed"], e["after"], e["pct"]), (4996, 2341, 2655, 46.86))
        self.assertTrue(p["restart_required"])
        self.assertEqual(len(p["token"]), 16)
        plan = json.load(open(p["plan_path"]))
        self.assertEqual((plan["version"], plan["origin"], plan["scan_sha"] != ""), (1, "ux-manual", True))
        self.assertEqual(len(plan["changes"]), 4)
        self.assertEqual(oct(os.stat(p["plan_path"]).st_mode & 0o777), "0o600")

    def test_no_double_count_plugin_and_skill(self):
        skill(self.cfg, "antislop-s0", "y" * 400)  # same name as one of the plugin's skills
        s = self.scan()
        rc, p, _ = self.pv([self.cid(s, "antislop"), self.cid(s, "antislop-s0")], s)
        self.assertEqual((rc, p["estimate"]["removed"]), (0, 304))
        self.assertEqual(UO.removed_tokens([c for c in s["components"] if c["id"] in (self.cid(s, "antislop"), self.cid(s, "antislop-s0"))]), 304)

    def test_connectors_selectable(self):
        json.dump({"claudeAiMcpEverConnected": ["claude.ai Gmail"]}, open(os.path.join(self.cfg, ".claude.json"), "w"))
        s = self.scan()
        c = next(c for c in s["components"] if c["type"] == "connector")
        self.assertEqual((c["actions"], c["risk"][:6]), (["disable-all"], "medium"))
        rc, p, _ = self.pv([c["id"]])
        self.assertEqual(rc, 0)
        self.assertEqual(json.load(open(p["plan_path"]))["changes"][0]["key"], "disableClaudeAiConnectors")


class ApplyTests(Base):
    def apply(self, token, proj=None):
        return self.ux("optimize", "apply", "--token", token, proj=proj)

    def test_apply_requires_matching_token(self):
        self.preview(UNUSED)
        for t in ("0" * 16, "../../etc/passwd", "short", ""):
            rc, out, _ = self.apply(t)
            self.assertEqual(rc, 2, t)
        self.assertFalse(os.path.exists(self.local))

    def test_apply_refuses_tampered_or_stale_or_concurrent_change(self):
        p = self.preview(UNUSED)
        # tampered: plan edited (same token filename)
        plan = json.load(open(p["plan_path"]))
        plan["changes"].append({"key": "model", "path": ["model"], "value": "haiku"})
        open(p["plan_path"], "w").write(json.dumps(plan))
        rc, out, _ = self.apply(p["token"])
        self.assertEqual(rc, 2)
        self.assertFalse(os.path.exists(self.local))
        # forged token = hash of the edited file, under a different name: still not the file's own
        # stale
        p = self.preview(UNUSED[:2])
        plan = json.load(open(p["plan_path"]))
        plan["created_ts"] = time.time() - 4000
        b = (json.dumps(plan, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n").encode()
        tok = hashlib.sha256(b).hexdigest()[:16]
        open(os.path.join(os.path.dirname(p["plan_path"]), tok + ".json"), "wb").write(b)
        rc, out, _ = self.apply(tok)
        self.assertEqual(rc, 2)
        self.assertIn("error", out)
        self.assertFalse(os.path.exists(self.local))
        # concurrent change
        p = self.preview(UNUSED)
        self.write_local('{"model": "sonnet"}\n')
        before = open(self.local, "rb").read()
        rc, out, _ = self.apply(p["token"])
        self.assertNotEqual(rc, 0)
        self.assertEqual(open(self.local, "rb").read(), before)

    def test_apply_then_restore_list_and_restore(self):
        self.write_local('{"model": "sonnet"}\n')
        orig = open(self.local, "rb").read()
        p = self.preview(UNUSED)
        rc, out, _ = self.apply(p["token"])
        self.assertEqual(rc, 0, out)
        self.assertTrue(out["applied"] and out["verified"] and out["restart_required"])
        self.assertFalse(os.path.exists(p["plan_path"]))
        eff = P.merged(self.proj)
        self.assertEqual([k for k, v in eff["enabledPlugins"].items() if v is False and k.split("@")[0] in UNUSED].__len__(), 4)
        rc, lst, _ = self.ux("restore", "list")
        self.assertEqual(rc, 0)
        m = lst["restores"][0]
        self.assertEqual((m["id"], m["state"], m["backup_present"], m["est_tokens"]), (out["restore_id"], "clean", True, 2341))
        self.assertIn("ctx restore --id " + m["id"], m["restore_cmd"])
        self.assertEqual(len(m["changes"]), 4)
        with open(self.local, "a") as f:
            f.write(" ")
        self.assertEqual(self.ux("restore", "list")[1]["restores"][0]["state"], "modified-since")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(P.restore(self.proj, m["id"], True), 0)
        self.assertEqual(open(self.local, "rb").read(), orig)
        self.assertEqual(self.ux("restore", "list")[1]["restores"][0]["state"], "restored")

    def test_worktree_detection_and_project_isolation(self):
        other = os.path.join(self.root, "other")
        os.makedirs(other)
        self.transcripts(6, other)
        p = self.preview(UNUSED)
        rc, out, _ = self.apply(p["token"], proj=other)
        self.assertEqual(rc, 2)
        self.assertFalse(os.path.exists(os.path.join(other, ".claude", "settings.local.json")))
        git = lambda cwd, *a: subprocess.run(["git", "-C", cwd, *a], check=True, capture_output=True)
        git(self.proj, "init", "-q")
        git(self.proj, "-c", "user.email=a@b", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "i")
        wt = os.path.join(self.root, "wt")
        git(self.proj, "worktree", "add", "-q", wt)
        s = self.scan(proj=wt)
        self.assertTrue(s["project"]["worktree"])
        self.assertEqual(os.path.realpath(s["project"]["main_checkout"]), os.path.realpath(self.proj))

    def test_no_global_settings_written(self):
        gl = os.path.join(self.cfg, "settings.local.json")
        h = lambda: {k: v for k, v in tree_hash(self.cfg).items() if not k.startswith("projects/")}
        before = h()
        p = self.preview(UNUSED)
        self.assertEqual(self.apply(p["token"])[0], 0)
        self.assertEqual(sha_file(self.global_settings), self.global_sha)
        self.assertFalse(os.path.exists(gl))
        self.assertEqual(h(), before)

    def test_legacy_v1_plan_still_applies(self):
        plan = P.make_plan(self.proj, 14, allow=["antislop"])
        path = os.path.join(self.root, "legacy.json")
        json.dump(plan, open(path, "w"))
        o = io.StringIO()
        with contextlib.redirect_stdout(o):
            rc = P.main(["ctx", "apply", path, "--yes", "--project", self.proj])
        self.assertEqual(rc, 0)
        # and a ux plan is accepted by the same command
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(P.restore(self.proj), 0)
        p = self.preview(("code-simplifier",))
        with contextlib.redirect_stdout(o):
            rc = P.main(["ctx", "apply", p["plan_path"], "--yes", "--project", self.proj])
        self.assertEqual(rc, 0)


class BarTests(unittest.TestCase):
    def test_bar(self):
        self.assertEqual(UO.bar(0.5, 4), "[##··]".replace("·", "."))
        self.assertTrue(UO.bar(2).isascii() and UO.bar(-1).isascii())




class ReviewFixTests(Base):
    def apply(self, token, proj=None):
        return self.ux("optimize", "apply", "--token", token, proj=proj)

    def test_protect_list_survives_config_load(self):
        os.makedirs(A.aar_home(), exist_ok=True)
        json.dump({"ux": {"protect": ["modern-web-guidance"]}}, open(A.user_config_path(), "w"))
        self.assertEqual(A.validate({"ux": {"protect": ["foo"]}}), [])
        self.assertTrue(A.validate({"ux": {"protect": [1]}}))
        c = next(c for c in self.scan()["components"] if c["name"].startswith("modern-web"))
        self.assertEqual(c["class"], "PROTECTED")

    def forged(self, plan):
        b = (json.dumps(plan, sort_keys=True, separators=(",", ":")) + "\n").encode()
        tok = hashlib.sha256(b).hexdigest()[:16]
        os.makedirs(UO.plans_dir(), exist_ok=True)
        open(os.path.join(UO.plans_dir(), tok + ".json"), "wb").write(b)
        return tok

    def test_apply_refuses_self_consistent_forged_plans(self):
        p = self.preview(UNUSED[:1])
        base = json.load(open(p["plan_path"]))
        evil = {"key": "model", "path": ["model"], "value": "haiku"}
        variants = []
        v = json.loads(json.dumps(base)); v["changes"].append(evil); variants.append(v)  # extra change not in selection
        v = json.loads(json.dumps(base)); v["selection"] = []; variants.append(v)
        v = json.loads(json.dumps(base)); v["changes"] = [evil]; variants.append(v)
        v = json.loads(json.dumps(base)); v["changes"][0]["value"] = True; variants.append(v)
        v = json.loads(json.dumps(base)); v["selection"][0]["action"] = "off"; variants.append(v)
        for v in variants:
            rc, out, _ = self.apply(self.forged(v))
            self.assertEqual(rc, 2, v["changes"])
            self.assertFalse(os.path.exists(self.local))

    def test_preview_requires_matching_scan_sha(self):
        s = self.scan()
        cid = self.cid(s, "antislop")
        plans = os.path.join(A.aar_home(), "ux", "plans")
        for args in (["--select", cid], ["--scan-sha", "0" * 16, "--select", cid]):
            rc, out, _ = self.ux("optimize", "preview", *args)
            self.assertEqual(rc, 2)
            self.assertIn("error", out)
        self.assertFalse(os.path.isdir(plans) and os.listdir(plans))

    def test_skill_actions_off_and_texts(self):
        skill(self.cfg, "lonely", "y" * 400)
        s = self.scan()
        cid = self.cid(s, "lonely")
        texts = {}
        for act in ("off", "user-invocable-only", "name-only"):
            rc, p, _ = self.pv([f"{cid}:{act}"], s)
            self.assertEqual(rc, 0)
            texts[act] = p["capabilities_lost"][0]
            self.assertEqual(p["changes"][0]["value"], act)
        self.assertEqual(len(set(texts.values())), 3)
        self.assertIn("not invocable", texts["off"])
        rc, p, _ = self.pv([f"{cid}:off"], s)
        self.assertEqual(self.apply(p["token"])[0], 0)
        self.assertEqual(json.load(open(self.local))["skillOverrides"]["lonely"], "off")

    def test_claudemd_protects_by_dependency_name(self):
        open(os.path.join(self.proj, "CLAUDE.md"), "w").write("Always use antislop-s0 when writing.\n")
        c = next(c for c in self.scan()["components"] if c["name"].startswith("antislop"))
        self.assertEqual(c["class"], "PROTECTED")

    def test_base_name_collision_plugin_vs_skill(self):
        skill(self.cfg, "antislop", "y" * 400)
        s = self.scan()
        plug = next(c for c in s["components"] if c["name"] == "antislop@m")
        rc, p, _ = self.pv([plug["id"]], s)
        self.assertEqual((rc, [c["key"] for c in p["changes"]]), (0, ["enabledPlugins.antislop@m"]))
        sk = next(c for c in s["components"] if c["type"] == "skill" and c["name"] == "antislop")
        rc, p, _ = self.pv([sk["id"]], s)
        self.assertEqual((rc, [c["key"] for c in p["changes"]]), (0, ["skillOverrides.antislop"]))

    def test_preview_target_and_worktree_warning(self):
        p = self.preview(UNUSED[:1])
        self.assertEqual(p["target"], self.local)
        self.assertFalse(p["warnings"])
        git = lambda cwd, *a: subprocess.run(["git", "-C", cwd, *a], check=True, capture_output=True)
        git(self.proj, "init", "-q")
        git(self.proj, "-c", "user.email=a@b", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "i")
        wt = os.path.join(self.root, "wt")
        git(self.proj, "worktree", "add", "-q", wt)
        self.transcripts(6, wt)
        s = self.scan(proj=wt)
        rc, p, _ = self.pv([self.cid(s, "antislop")], s, proj=wt)
        self.assertEqual(rc, 0)
        self.assertEqual((os.path.realpath(p["target"]), os.path.realpath(p["main_checkout"])), (os.path.realpath(self.local), os.path.realpath(self.proj)))
        self.assertTrue(any("main checkout" in w and "worktrees" in w for w in p["warnings"]))

    def test_restore_list_skips_malformed_manifests(self):
        base = P.pdir(self.proj)
        for n, m in (("a1", {"id": "a1"}), ("a2", {"id": "a2", "after_sha": "x", "before_sha": "y", "existed": False, "plan": "oops"}), ("a3", ["x"]), ("a4", {"id": "../z"})):
            os.makedirs(os.path.join(base, n))
            json.dump(m, open(os.path.join(base, n, "manifest.json"), "w"))
        rc, lst, _ = self.ux("restore", "list")
        self.assertEqual(rc, 0)
        self.assertGreaterEqual(len(lst["warnings"]), 3)
        self.assertEqual([r["id"] for r in lst["restores"]], [])

    def test_agents_show_model_effort_purpose_and_scope(self):
        ad = os.path.join(self.cfg, "agents")
        os.makedirs(ad)
        open(os.path.join(ad, "rev.md"), "w").write("---\nname: rev\ndescription: Reviews code\nmodel: sonnet\neffort: high\n---\nbody\n")
        s = self.scan()
        a = next(c for c in s["components"] if c["type"] == "agent" and c["name"] == "rev")
        self.assertEqual((a["model"], a["effort"], a["function"], a["scope"], a["class"]), ("sonnet", "high", "Reviews code", "inspect-only", "UNKNOWN"))
        self.assertEqual(next(c for c in s["components"] if c["type"] == "mcp" or c["scope"] == "inspect-only")["scope"], "inspect-only")

    def test_old_plans_pruned_on_preview(self):
        os.makedirs(UO.plans_dir(), exist_ok=True)
        old = os.path.join(UO.plans_dir(), "a" * 16 + ".json")
        open(old, "w").write("{}")
        os.utime(old, (time.time() - 90000,) * 2)
        self.preview(UNUSED[:1])
        self.assertFalse(os.path.exists(old))


    def selfhashed(self, base, **over):
        plan = json.loads(json.dumps(base))
        plan.update(over)
        return ReviewFixTests.forged(self, plan)

    def test_apply_rechecks_current_classes(self):
        base = json.load(open(self.preview(UNUSED[:1])["plan_path"]))
        ch = {"key": "enabledPlugins.aar@m", "path": ["enabledPlugins", "aar@m"], "value": False}
        tok = self.selfhashed(base, changes=[ch], selection=[{"id": "c1", "name": "aar@m", "action": "disable"}])
        rc, out, _ = self.apply(tok)
        self.assertEqual(rc, 2)
        self.assertIn("error", out)
        self.assertFalse(os.path.exists(self.local))

    def test_apply_bad_created_ts_refused_cleanly(self):
        base = json.load(open(self.preview(UNUSED[:1])["plan_path"]))
        for v in ("x", None, [1], {"a": 1}):
            rc, out, _ = self.apply(self.selfhashed(base, created_ts=v))
            self.assertEqual(rc, 2, v)
            self.assertIn("error", out)

    def test_protect_matches_full_name_and_base_case_insensitive(self):
        os.makedirs(A.aar_home(), exist_ok=True)
        for entry in ("Antislop@M", "ANTISLOP"):
            json.dump({"ux": {"protect": [entry]}}, open(A.user_config_path(), "w"))
            c = next(c for c in self.scan()["components"] if c["name"] == "antislop@m")
            self.assertEqual(c["class"], "PROTECTED", entry)

    def test_two_hour_old_plan_not_pruned_but_stale(self):
        p = self.preview(UNUSED[:1])
        plan = json.load(open(p["plan_path"]))
        plan["created_ts"] = time.time() - 7200
        tok = self.selfhashed(plan)
        path = os.path.join(UO.plans_dir(), tok + ".json")
        os.utime(path, (time.time() - 7200,) * 2)
        self.preview(UNUSED[1:2])
        self.assertTrue(os.path.exists(path))
        rc, out, _ = self.apply(tok)
        self.assertEqual(rc, 2)
        self.assertIn("stale", out["error"])


    def test_gitignore_warning_in_preview_and_apply(self):
        os.environ["GIT_CONFIG_GLOBAL"], os.environ["XDG_CONFIG_HOME"] = os.devnull, self.root  # a global excludes file could already ignore it
        subprocess.run(["git", "-C", self.proj, "init", "-q"], check=True, capture_output=True)
        p = self.preview(UNUSED[:1])
        self.assertTrue(any("not covered by .gitignore" in w for w in p["warnings"]), p["warnings"])
        rc, out, _ = self.apply(p["token"])
        self.assertEqual(rc, 0)
        self.assertTrue(any("not covered by .gitignore" in w for w in out["warnings"]), out)

    def test_plan_cleanup_failure_is_a_warning_not_a_failure(self):
        from unittest import mock
        p = self.preview(UNUSED[:1])
        with mock.patch.object(os, "remove", side_effect=OSError("denied")):
            rc, out, _ = self.apply(p["token"])
        self.assertEqual(rc, 0)
        self.assertTrue(out["applied"])
        self.assertTrue(any("plan file" in w for w in out["warnings"]), out)
        self.assertTrue(os.path.exists(self.local))


if __name__ == "__main__":
    unittest.main()
