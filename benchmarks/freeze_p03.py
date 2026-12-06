#!/usr/bin/env python3
"""P03 freeze: sha256 of fixtures/impl-*/** (repo, hidden, solution, meta, prompts), eval_impl.py and the README P03 section.

python3 freeze_p03.py          # writes fixtures/P03_FROZEN.json (refuses to overwrite)
Future evaluator fixes go in eval_impl_v2.py (new file + new freeze), never by editing v1.
"""
import hashlib, json, os, sys, time

B = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(B, "fixtures", "P03_FROZEN.json")


def sha(b):
    return hashlib.sha256(b).hexdigest()


def readme_section(b=B):
    s = open(os.path.join(b, "README.md")).read().split("\n")
    i = next((k for k, l in enumerate(s) if l.startswith("## P03")), None)
    if i is None:
        return None
    j = next((k for k in range(i + 1, len(s)) if s[k].startswith("## ")), len(s))
    return "\n".join(s[i:j]).rstrip() + "\n"


def hashes(b=B):
    out = {}
    for fx in sorted(d for d in os.listdir(os.path.join(b, "fixtures")) if d.startswith("impl-")):
        root = os.path.join(b, "fixtures", fx)
        for d, ds, fs in os.walk(root):
            ds[:] = [x for x in ds if x != "__pycache__"]
            for f in fs:
                if not f.endswith(".pyc"):
                    p = os.path.join(d, f)
                    out[os.path.relpath(p, b)] = sha(open(p, "rb").read())
    out["eval_impl.py"] = sha(open(os.path.join(b, "eval_impl.py"), "rb").read())
    sec = readme_section(b)
    out["README.md#P03"] = sha(sec.encode()) if sec else None
    return out


def verify(b=B):
    """-> list of mismatch strings (empty = frozen files intact)."""
    p = os.path.join(b, "fixtures", "P03_FROZEN.json")
    if not os.path.exists(p):
        return ["P03_FROZEN.json missing"]
    want, now = json.load(open(p))["files"], hashes(b)
    return ["%s: %s" % (k, "missing" if k not in now else "changed" if k in want else "new file") for k in sorted(set(want) | set(now))
            if want.get(k) != now.get(k)]


def main():
    if os.path.exists(OUT):
        sys.exit("already frozen: %s (create eval_impl_v2.py and a new freeze instead)" % OUT)
    h = hashes()
    if h["README.md#P03"] is None:
        sys.exit("README.md has no '## P03' section")
    json.dump({"frozen_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "files": h}, open(OUT, "w"), indent=1, sort_keys=True)
    print("frozen %d entries -> %s" % (len(h), OUT))


if __name__ == "__main__":
    main()
