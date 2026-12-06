#!/usr/bin/env python3
"""UX overhead of this tree vs a baseline tag (default v1.2.0), no model calls. Stdlib only.

  python3 benchmarks/ux_overhead.py [--base v1.2.0] [-n 50] [-o docs/ux-overhead.json]
Measures: policy.md bytes; startup-visible description bytes (skills without disable-model-invocation + agents + commands);
size of the state AAR adds (lifecycle keys in state.json after N synthetic prompts, one optimizer plan file, ux config defaults);
wall time of one UserPromptSubmit hook invocation (interpreter start included), base vs now, alternating, same synthetic state.
Everything runs in throwaway AAR_HOME / CLAUDE_CONFIG_DIR / project dirs. Numbers are as measured on this machine, not a claim.
"""
import argparse, json, os, re, shutil, statistics, subprocess, sys, tempfile, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SID = "ovh"


def fm(path):
    """(frontmatter dict of simple `key: value` lines)"""
    try:
        t = open(path, encoding="utf-8").read()
    except OSError:
        return {}
    m = re.match(r"---\n(.*?)\n---", t, re.S)
    return dict(re.findall(r"^([A-Za-z-]+):\s*(.*)$", m.group(1), re.M)) if m else {}


def startup_visible(tree):
    """Bytes of description text Claude Code loads into context at startup: model-invocable skills, agents, commands."""
    pl, out = os.path.join(tree, "plugin"), {"skills": 0, "agents": 0, "commands": 0, "manual_skills_not_loaded": 0}
    sk = os.path.join(pl, "skills")
    for n in sorted(os.listdir(sk)) if os.path.isdir(sk) else ():
        f = fm(os.path.join(sk, n, "SKILL.md"))
        out["manual_skills_not_loaded" if f.get("disable-model-invocation") == "true" else "skills"] += len(f.get("description", "").encode())
    for kind in ("agents", "commands"):
        d = os.path.join(pl, kind)
        for n in sorted(os.listdir(d)) if os.path.isdir(d) else ():
            if n.endswith(".md"):
                out[kind] += len(fm(os.path.join(d, n)).get("description", "").encode())
    out["total"] = out["skills"] + out["agents"] + out["commands"]
    return out


def payload(cwd, i):
    return {"session_id": SID, "cwd": cwd, "hook_event_name": "UserPromptSubmit", "prompt": f"synthetic prompt {i}"}


def once(tree, home, cfg, pl):
    env = {**os.environ, "AAR_HOME": home, "CLAUDE_CONFIG_DIR": cfg}
    env.pop("AAR_PROJECTS", None)
    t = time.perf_counter()
    p = subprocess.run([sys.executable, os.path.join(tree, "plugin", "runtime", "aar_hook.py")], input=json.dumps(pl), capture_output=True, text=True, env=env)
    dt = (time.perf_counter() - t) * 1000
    assert p.returncode == 0, p.stderr
    return dt, p.stdout


def seed(home, cwd, ctx):
    sd = os.path.join(home, "state", SID)
    os.makedirs(sd, exist_ok=True)
    if ctx:  # same synthetic statusline output for both trees
        json.dump({"pct": 90, "tokens": 360000, "ts": time.time() + 86400}, open(os.path.join(sd, "ctx.json"), "w"))


def stats(xs):
    xs = sorted(xs)
    return {"median_ms": round(statistics.median(xs), 1), "p90_ms": round(xs[min(len(xs) - 1, int(0.9 * len(xs)))], 1), "n": len(xs)}


def latency(base_tree, n):
    out = {}
    for scen, ctx in (("no_ctx_json_healthy", False), ("ctx_90pct_critical", True)):
        tmp = tempfile.mkdtemp()
        try:
            cwd, cfg = os.path.join(tmp, "proj"), os.path.join(tmp, "cfg")
            os.makedirs(cwd), os.makedirs(cfg)
            trees, homes, res, notices = {"base": base_tree, "now": ROOT}, {}, {"base": [], "now": []}, {"base": 0, "now": 0}
            for k in trees:
                homes[k] = os.path.join(tmp, "home-" + k)
                seed(homes[k], cwd, ctx)
            for i in range(-2, n):  # i < 0: warm-up, discarded
                for k in (("base", "now") if i % 2 == 0 else ("now", "base")):
                    dt, so = once(trees[k], homes[k], cfg, payload(cwd, i))
                    notices[k] += "AAR Context Warning" in so  # warm-up included: the first notice is emitted there
                    if i >= 0:
                        res[k].append(dt)
            b, w = stats(res["base"]), stats(res["now"])
            out[scen] = {"base": b, "now": w, "delta_median_ms": round(w["median_ms"] - b["median_ms"], 1),
                         "delta_p90_ms": round(w["p90_ms"] - b["p90_ms"], 1), "lifecycle_notices_emitted_incl_warmup": notices}
            if ctx:
                sizes = {}
                for k in trees:
                    p = os.path.join(homes[k], "state", SID, "state.json")
                    st = json.load(open(p)) if os.path.exists(p) else {}
                    sizes[k] = {"state_json_bytes": os.path.getsize(p) if os.path.exists(p) else 0,
                                "lc_keys_bytes": {x: len(json.dumps(v)) for x, v in st.items() if x.startswith("lc_")}}
                out["state_after_synthetic_run"] = {"prompts": n + 2, "scenario": scen, **sizes}
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    return out


def plan_size():
    """Bytes of one optimizer plan file for a synthetic fixture (3 unused plugins x 1 skill, 6 transcripts); None if the ux backend is missing."""
    sys.path.insert(0, os.path.join(ROOT, "plugin", "runtime"))
    import doctor
    tmp = tempfile.mkdtemp()
    try:
        cfg, proj, home = (os.path.join(tmp, x) for x in ("cfg", "proj", "home"))
        inst, ep = {}, {}
        for n, kb in (("alpha", 6), ("beta", 2), ("gamma", 1)):
            ip = os.path.join(cfg, "plugins", "cache", "m", n, "1")
            os.makedirs(os.path.join(ip, "skills", n + "-s"))
            open(os.path.join(ip, "skills", n + "-s", "SKILL.md"), "w").write(f"---\nname: {n}-s\ndescription: {'x' * kb * 1000}\n---\nbody\n")
            inst[n + "@m"], ep[n + "@m"] = [{"scope": "user", "installPath": ip}], True
        json.dump({"enabledPlugins": ep}, open(os.path.join(cfg, "settings.json"), "w"))
        json.dump({"version": 2, "plugins": inst}, open(os.path.join(cfg, "plugins", "installed_plugins.json"), "w"))
        pd = os.path.join(cfg, "projects", doctor.slug(proj))
        os.makedirs(pd), os.makedirs(proj)
        for i in range(6):
            open(os.path.join(pd, f"s{i}.jsonl"), "w").write(json.dumps({"message": {"content": []}}) + "\n")
        env = {**os.environ, "CLAUDE_CONFIG_DIR": cfg, "AAR_HOME": os.path.join(home, "aar")}
        run = lambda *a: json.loads(subprocess.run([sys.executable, os.path.join(ROOT, "plugin", "runtime", "aar.py"), "ux", "optimize", *a, "--project", proj, "--json", "--lang", "en"],
                                                   capture_output=True, text=True, env=env, check=True).stdout)
        sc = run("scan")
        sel = [c["id"] for c in sc["components"] if c["type"] == "plugin" and c["class"] == "RECOMMENDED"]
        pv = run("preview", "--select", *sel, "--scan-sha", sc["scan_sha"])
        return {"selected": len(sel), "plan_file_bytes": os.path.getsize(pv["plan_path"]) if "plan_path" in pv else None,
                "plan_lifetime": "deleted after apply; ignored after 3600 s"}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--base", default="v1.2.0")
    ap.add_argument("-n", type=int, default=50)
    ap.add_argument("-o", "--output")
    a = ap.parse_args(argv)
    tmp = tempfile.mkdtemp()
    try:
        base = os.path.join(tmp, "base")
        os.makedirs(base)
        arc = subprocess.run(["git", "-C", ROOT, "archive", a.base, "plugin"], capture_output=True, check=True).stdout
        subprocess.run(["tar", "-x", "-C", base], input=arc, check=True)
        pb = os.path.getsize(os.path.join(base, "plugin", "runtime", "policy.md"))
        pn = os.path.getsize(os.path.join(ROOT, "plugin", "runtime", "policy.md"))
        cfgd = json.load(open(os.path.join(ROOT, "plugin", "runtime", "defaults.json")))
        res = {"base": a.base, "note": "measured on one machine, synthetic state; see docs/interactive-ux.md",
               "policy_md_bytes": {"base": pb, "now": pn, "delta": pn - pb},
               "startup_visible_description_bytes": {"base": startup_visible(base), "now": startup_visible(ROOT)},
               "new_persistent_state": {"ux_lifecycle_config_defaults_bytes": len(json.dumps({k: cfgd[k] for k in ("ux", "lifecycle")})), "optimizer_plan": plan_size()},
               "hook_latency_user_prompt_submit": latency(base, a.n)}
        txt = json.dumps(res, indent=1)
        if a.output:
            open(a.output, "w").write(txt + "\n")
        print(txt)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
