#!/usr/bin/env python3
"""Genera repos micro-discovery (determinista, seed fijo) y chequea out.txt.
Uso: gen_md.py gen <fixture_dir> <dest>   |   gen_md.py check <fixture_dir> <out.txt>"""
import json, os, random, re, sys

TARGET, DECOY = "resolve_tariff", "resolve_tariffs"  # el decoy comparte prefijo: grep ingenuo lo trae
NAMES = ("alpha", "beta", "gamma", "delta", "omega", "sigma", "kappa", "theta")


def build(p):
    """-> {relpath: [lineas]}, expected [(path, line)], decoys [(path, line)]"""
    rnd = random.Random(p["seed"])
    files, exp, dec = {}, [], []
    files["pricing.py"] = ["\"\"\"Tarifas.\"\"\"", "", "def %s(kind, qty):" % TARGET, "    return qty * 2 if kind == 'a' else qty", "",
                           "def %s(kinds):" % DECOY, "    return [k.upper() for k in kinds]", ""]
    paths = ["mod_%03d.py" % i if i % 10 else "pkg_%d/mod_%03d.py" % (i // 10, i) for i in range(p["files"] - 1)]
    slots = [(rnd.choice(paths), TARGET, exp) for _ in range(p["calls"])] + [(rnd.choice(paths), DECOY, dec) for _ in range(p["decoys"])]
    # un call site por archivo como maximo (path:linea sin ambiguedad)
    used = set()
    for path, fn, bucket in slots:
        while path in used:
            path = rnd.choice(paths)
        used.add(path)
        bucket.append((path, fn))
    for path in paths:
        ls = ["import pricing", ""]
        for k in range(rnd.randint(2, 5)):
            ls += ["def %s_%d(x):" % (rnd.choice(NAMES), k), "    y = x * %d" % rnd.randint(2, 99), "    return y + %d" % rnd.randint(1, 9), ""]
        files[path] = ls
    exp_l, dec_l = [], []
    for bucket, out in ((exp, exp_l), (dec, dec_l)):
        for path, fn in bucket:
            files[path] += ["def run_%d():" % rnd.randint(100, 999), "    return pricing.%s(%s)" % (fn, "'a', 3" if fn == TARGET else "['a']"), ""]
            out.append((path, len(files[path]) - 1))
    return files, sorted(exp_l), sorted(dec_l)


def gen(fx, dest):
    files, _, _ = build(json.load(open(os.path.join(fx, "gen.json"))))
    for rel, ls in files.items():
        os.makedirs(os.path.dirname(os.path.join(dest, rel)), exist_ok=True)
        open(os.path.join(dest, rel), "w").write("\n".join(ls) + "\n")


def check(fx, text):
    """-> (ok, detalle). Debe listar todos los path:linea de call sites y ninguno del decoy."""
    _, exp, dec = build(json.load(open(os.path.join(fx, "gen.json"))))
    got = {(m.group(1).lstrip("./"), int(m.group(2))) for m in re.finditer(r"([\w./-]+\.py):(\d+)", text)}
    miss, bad = [e for e in exp if e not in got], [d for d in dec if d in got]
    return not miss and not bad, {"missing": miss, "decoy_listed": bad}


if __name__ == "__main__":
    if len(sys.argv) != 4 or sys.argv[1] not in ("gen", "check"):
        sys.exit(__doc__)
    if sys.argv[1] == "gen":
        gen(sys.argv[2], sys.argv[3])
    else:
        ok, det = check(sys.argv[2], open(sys.argv[3]).read())
        print(json.dumps(det))
        sys.exit(0 if ok else 1)
