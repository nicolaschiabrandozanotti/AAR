#!/usr/bin/env python3
"""Hook overhead without a model: wall time of ONE hook invocation (interpreter start included), two source trees.

  python3 benchmarks/hook_overhead.py --old DIR_V111 [--new DIR_HEAD] [-n 40]
DIR = a tree containing plugin/runtime/aar_hook.py (e.g. `git archive v1.1.1 | tar -x -C DIR`). Default --new = this repo.
Runs alternate old/new per iteration, against a throwaway AAR_HOME with a realistic state (loop.json of 20 agents x 200 sigs,
as in the A8 test). Never touches ~/.claude or the real AAR_HOME.
"""
import argparse, json, os, shutil, statistics, subprocess, sys, tempfile, time

HERE = os.path.dirname(os.path.abspath(__file__))
SID = "bench"


def events(cwd, i):
    base = {"session_id": SID, "cwd": cwd}
    rd = os.path.join(cwd, f"f{i % 5}.py")
    return {
        "SessionStart": {**base, "hook_event_name": "SessionStart", "source": "startup"},
        "PostToolUse Bash": {**base, "hook_event_name": "PostToolUse", "tool_name": "Bash", "tool_input": {"command": f"make t{i}"},
                             "tool_response": {"stdout": "ok\n" * 5, "stderr": "", "interrupted": False}},
        "PostToolUse Read": {**base, "hook_event_name": "PostToolUse", "tool_name": "Read", "tool_input": {"file_path": rd},
                             "tool_response": {"file": {"filePath": rd, "content": "x = 1\n" * 20}}},
        "PreToolUse Bash": {**base, "hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": f"ls -la t{i}"}},
    }


def seed(home, cwd):
    sd = os.path.join(home, "state", SID)
    os.makedirs(sd, exist_ok=True)
    loop = {"_epoch": 5}
    for a in range(20):
        loop["main" if a == 0 else f"a{a}"] = {"sigs": {f"{a:02d}{i:014d}": ["0" * 16, 5, 1, 0] for i in range(200)},
                                              "reads": {f"/p/{i}|None|None": [1, 2, 0, 0] for i in range(200)}}
    with open(os.path.join(sd, "loop.json"), "w") as f:
        json.dump(loop, f)
    for k in range(5):
        with open(os.path.join(cwd, f"f{k}.py"), "w") as f:
            f.write("x = 1\n" * 20)


def once(root, home, cfg, payload):
    env = {**os.environ, "AAR_HOME": home, "CLAUDE_CONFIG_DIR": cfg}
    t = time.perf_counter()
    p = subprocess.run([sys.executable, os.path.join(root, "plugin", "runtime", "aar_hook.py")], input=json.dumps(payload),
                       capture_output=True, text=True, env=env)
    dt = time.perf_counter() - t
    assert p.returncode == 0, p.stderr
    return dt * 1000


def stats(xs):
    xs = sorted(xs)
    return {"median_ms": round(statistics.median(xs), 1), "p90_ms": round(xs[min(len(xs) - 1, int(0.9 * len(xs)))], 1)}


def run(old, new, n):
    tmp = tempfile.mkdtemp()
    try:
        homes = {k: os.path.join(tmp, k) for k in ("old", "new")}
        cwd, cfg = os.path.join(tmp, "proj"), os.path.join(tmp, "cfg")
        os.makedirs(cwd), os.makedirs(cfg)
        for h in homes.values():
            seed(h, cwd)
        roots = {"old": old, "new": new}
        res = {}
        for i in range(-2, n):  # i < 0: warm-up, discarded
            for name in (("old", "new") if i % 2 == 0 else ("new", "old")):
                for ev, pl in events(cwd, i).items():
                    dt = once(roots[name], homes[name], cfg, pl)
                    if i >= 0:
                        res.setdefault(ev, {"old": [], "new": []})[name].append(dt)
        out = {}
        for ev, d in res.items():
            o, w = stats(d["old"]), stats(d["new"])
            out[ev] = {"old": o, "new": w, "delta_median_ms": round(w["median_ms"] - o["median_ms"], 1),
                       "delta_p90_ms": round(w["p90_ms"] - o["p90_ms"], 1)}
        return out
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--old", required=True)
    ap.add_argument("--new", default=os.path.dirname(HERE))
    ap.add_argument("-n", type=int, default=40)
    a = ap.parse_args(argv)
    print(json.dumps(run(a.old, a.new, a.n), indent=1))


if __name__ == "__main__":
    main()
