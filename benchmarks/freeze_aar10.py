#!/usr/bin/env python3
"""AAR 1.0 screening freeze: sha256 of prompts/cells, new fixtures, checkers, the runner and the reused harness, the INSTALLED plugin
(cache dir ~/.claude/plugins/cache/aar/aar/<ver>/, the code that really runs; the source tree may be moving) and the README section
'## AAR 1.0 screening'. run_aar10.py aborts (exit 3) if anything differs. To pin another plugin version: install it, delete
fixtures/AAR10_FROZEN.json on purpose and freeze again before running anything.

python3 freeze_aar10.py     # writes fixtures/AAR10_FROZEN.json (refuses to overwrite)
"""
import hashlib, json, os, sys, time

import run

B = os.path.dirname(os.path.abspath(__file__))
FILES = ["run_aar10.py", "aar10_check.py", "aar10_cells.json", "freeze_aar10.py", "run.py", "run_impl.py", "run_mt.py", "impl_metrics.py", "eval_impl.py",
         "freeze_p03.py", "fixtures/gen_mt.py", "fixtures/gen_disc.py"]
DIRS = ["fixtures/mt-m", "fixtures/disc-logs", "fixtures/impl-bugfix", "fixtures/impl-sdd"]
PLUGIN_DIRS = ("agents", "hooks", "runtime", "third_party")  # what the installed cache holds (no .claude-plugin)
SECTION = "## AAR 1.0 screening"


def sha(b):
    return hashlib.sha256(b).hexdigest()


def walk(root):
    for d, ds, fs in os.walk(root):
        ds[:] = sorted(x for x in ds if x != "__pycache__")
        for f in sorted(fs):
            if not f.endswith(".pyc"):
                yield os.path.join(d, f)


def tree_hash(root, subdirs=PLUGIN_DIRS):
    """One hash over (relative path, content) of the plugin code dirs; works on the source tree and on the installed cache copy."""
    h = hashlib.sha256()
    for s in subdirs:
        for p in walk(os.path.join(root, s)):
            h.update(os.path.relpath(p, root).encode() + b"\0" + open(p, "rb").read() + b"\0")
    return h.hexdigest()


def readme_section(b=B):
    s = open(os.path.join(b, "README.md")).read().split("\n")
    i = next((k for k, l in enumerate(s) if l.startswith(SECTION)), None)
    if i is None:
        return None
    j = next((k for k in range(i + 1, len(s)) if s[k].startswith("## ")), len(s))
    return "\n".join(s[i:j]).rstrip() + "\n"


def hashes(b=B):
    out = {f: sha(open(os.path.join(b, f), "rb").read()) for f in FILES}
    for d in DIRS:
        for p in walk(os.path.join(b, d)):
            out[os.path.relpath(p, b)] = sha(open(p, "rb").read())
    sec = readme_section(b)
    out["README.md#AAR10"] = sha(sec.encode()) if sec else None
    cache = run.plugin_cache()
    out["plugin_tree"] = tree_hash(cache) if cache != run.plugin_root() else None  # None: plugin not installed
    return out


def verify(b=B):
    """-> list of mismatch strings (empty = frozen)."""
    p = os.path.join(b, "fixtures", "AAR10_FROZEN.json")
    if not os.path.exists(p):
        return ["AAR10_FROZEN.json missing"]
    want, now = json.load(open(p))["files"], hashes(b)
    return ["%s: %s" % (k, "missing" if k not in now else "changed" if k in want else "new file") for k in sorted(set(want) | set(now))
            if want.get(k) != now.get(k)]


def main():
    out = os.path.join(B, "fixtures", "AAR10_FROZEN.json")
    if os.path.exists(out):
        sys.exit("already frozen: %s (a new screening needs a new freeze file/version)" % out)
    h = hashes()
    if h["README.md#AAR10"] is None:
        sys.exit("README.md has no '%s' section" % SECTION)
    if h["plugin_tree"] is None:
        sys.exit("aar@aar is not installed in the plugin cache: nothing to pin")
    json.dump({"frozen_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "plugin_cache": run.plugin_cache(), "files": h}, open(out, "w"), indent=1, sort_keys=True)
    print("frozen %d entries -> %s" % (len(h), out))


if __name__ == "__main__":
    main()
