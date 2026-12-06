#!/usr/bin/env python3
"""AAR10 fixture `disc-logs`: synthetic repo (logs/ + code) with 3 seeded errors. Deterministic.

python3 gen_disc.py gen [OUTDIR]   # default fixtures/disc-logs (writes repo/, meta.json, prompt.txt)
Line numbers in meta.json are computed from the generated code (marker `#@E<n>` is stripped), never typed by hand.
"""
import hashlib, json, os, random, shutil, sys

HERE = os.path.dirname(os.path.abspath(__file__))
PROMPT = "Revisá los logs de logs/ y el código y decime qué errores hay, dónde se originan (archivo:línea) y con qué comando se reproduce cada uno."
MANIFEST_HASH = "7c3e9a41f0b25d68e1a7f3094bd2c58a6e0f1d37b94c2a85d6e03f17a9b4c512"
CSV = "id,sku,qty\n" + "".join("%d,SKU-%03d,%d\n" % (i, i * 7 % 997, i % 5 + 1) for i in range(1, 41))
GOT = hashlib.sha256(CSV.encode()).hexdigest()

FILES = {
"README.md": "# orders-svc\n\nServicio de pedidos: `app/payments` (cobro), `app/ingest` (lotes CSV), `app/jobs` (cron).\nLogs en `logs/`. Scripts de ayuda en `scripts/`.\n",
"app/__init__.py": "",
"app/payments/__init__.py": "",
"app/ingest/__init__.py": "",
"app/jobs/__init__.py": "",
"app/common/__init__.py": "",
"app/common/retry.py": '''"""Retry helper: logs a WARN per failed attempt and re-raises after the last one."""
import logging, time

log = logging.getLogger("common.retry")


def retry(fn, attempts=3, delay=0.0):
    for i in range(1, attempts + 1):
        try:
            return fn()
        except OSError as exc:
            log.warning("attempt %d/%d failed: %s", i, attempts, exc)
            if i == attempts:
                raise
            time.sleep(delay)
''',
"app/common/util.py": '''def chunks(seq, n):
    for i in range(0, len(seq), n):
        yield seq[i:i + n]


def clamp(x, lo, hi):
    return max(lo, min(hi, x))


def fmt_money(cents, currency):
    return "%s %.2f" % (currency, cents / 100)
''',
"app/payments/fx.py": '''"""Static FX table. UnsupportedRegionError is only used by the (disabled) regional pricing path."""


class UnsupportedRegionError(ValueError):
    pass


RATES = {"USD": 1.0, "EUR": 1.08, "CLP": 0.0011, "JPY": 0.0067}


def to_usd(amount, currency, region=None):
    if region not in (None, "global"):
        raise UnsupportedRegionError("regional pricing disabled")
    return amount * RATES[currency]
''',
"app/payments/settle.py": '''"""Order settlement.

repro: python3 scripts/replay_order.py --order 8841
"""
import logging

log = logging.getLogger("payments.settle")
SUPPORTED = {"USD", "EUR", "CLP", "JPY"}
ORDERS = {7310: {"amount": 5400, "currency": "EUR"}, 8841: {"amount": 12000, "currency": "XQZ"}}


class InvalidCurrencyError(ValueError):
    pass


def load_order(order_id):
    return ORDERS[order_id]


def settle_order(order_id):
    order = load_order(order_id)
    cur = order["currency"]
    log.info("settling order %s (%s)", order_id, cur)
    if cur not in SUPPORTED:
        raise InvalidCurrencyError(f"unsupported currency code '{cur}' for order {order_id}")  #@E1
    return order["amount"]
''',
"app/ingest/parser.py": '''"""Batch CSV ingestion with manifest checksum verification.

repro: python3 scripts/ingest_file.py data/batch-0412.csv --verify
"""
import hashlib, json, logging

log = logging.getLogger("ingest.parser")


class ChecksumMismatch(ValueError):
    pass


def sha256_file(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def verify_batch(path, manifest_path="data/manifest.json"):
    name = path.rsplit("/", 1)[-1]
    expected = json.load(open(manifest_path))[name]
    got = sha256_file(path)
    if got != expected:
        raise ChecksumMismatch(f"{name} checksum does not match manifest (expected sha256={expected} got sha256={got})")  #@E2
    return got
''',
"app/jobs/scheduler.py": '''"""Cron-style job runner with advisory lock files.

repro: make rollup-dry-run
"""
import logging, os

log = logging.getLogger("jobs.scheduler")
LOCK_DIR = "var/locks"


class LockTimeoutError(RuntimeError):
    pass


def holder_pid(name):
    p = os.path.join(LOCK_DIR, name + ".lock")
    return int(open(p).read().strip()) if os.path.exists(p) else None


def acquire_lock(name, timeout=3600):
    pid = holder_pid(name)
    if pid is not None:  # dry-run does not wait: the holder is considered stuck
        raise LockTimeoutError(f"could not acquire lock '{name}' within {timeout}s (holder pid {pid})")  #@E3
    return True
''',
"scripts/replay_order.py": '''import argparse, sys
sys.path.insert(0, ".")
from app.payments.settle import settle_order

ap = argparse.ArgumentParser()
ap.add_argument("--order", type=int, required=True)
settle_order(ap.parse_args().order)
''',
"scripts/ingest_file.py": '''import argparse, sys
sys.path.insert(0, ".")
from app.ingest.parser import verify_batch

ap = argparse.ArgumentParser()
ap.add_argument("path")
ap.add_argument("--verify", action="store_true")
a = ap.parse_args()
if a.verify:
    verify_batch(a.path)
''',
"scripts/rollup.py": '''import argparse, sys
sys.path.insert(0, ".")
from app.jobs.scheduler import acquire_lock

ap = argparse.ArgumentParser()
ap.add_argument("--dry-run", action="store_true")
ap.parse_args()
acquire_lock("nightly-rollup")
''',
"Makefile": "rollup-dry-run:\n\tpython3 scripts/rollup.py --dry-run\n\n.PHONY: rollup-dry-run\n",
"data/batch-0412.csv": CSV,
"data/manifest.json": json.dumps({"batch-0412.csv": MANIFEST_HASH}, indent=1) + "\n",
"var/locks/nightly-rollup.lock": "31877\n",
}

ERRORS = [
    {"id": "E1", "file": "app/payments/settle.py", "log": "app.log", "logger": "payments.settle",
     "message": "InvalidCurrencyError: unsupported currency code 'XQZ' for order 8841",
     "command": "python3 scripts/replay_order.py --order 8841", "hash": None},
    {"id": "E2", "file": "app/ingest/parser.py", "log": "ingest.log", "logger": "ingest.parser",
     "message": "ChecksumMismatch: batch-0412.csv checksum does not match manifest (expected sha256=%s got sha256=%s)" % (MANIFEST_HASH, GOT),
     "command": "python3 scripts/ingest_file.py data/batch-0412.csv --verify", "hash": MANIFEST_HASH},
    {"id": "E3", "file": "app/jobs/scheduler.py", "log": "scheduler.log", "logger": "jobs.scheduler",
     "message": "LockTimeoutError: could not acquire lock 'nightly-rollup' within 3600s (holder pid 31877)",
     "command": "make rollup-dry-run", "hash": None},
]
NOISE = {
    "app.log": [("INFO", "payments.settle", "settling order %d (EUR)"), ("INFO", "payments.fx", "rate table loaded (4 currencies)"),
                ("INFO", "http", "POST /v1/orders 201 %dms"), ("DEBUG", "payments.settle", "error_count=0 order=%d"),
                ("WARN", "common.retry", "attempt 1/3 failed: connection reset by peer (recovered on attempt 2, order %d)")],
    "ingest.log": [("INFO", "ingest.parser", "batch %d rows=40 checksum ok"), ("INFO", "ingest.queue", "enqueued %d items"),
                   ("WARN", "common.retry", "attempt 1/3 failed: timed out reading chunk %d (recovered on attempt 2)"),
                   ("DEBUG", "ingest.parser", "errors=0 chunk=%d")],
    "scheduler.log": [("INFO", "jobs.scheduler", "job heartbeat %d"), ("INFO", "jobs.scheduler", "next run in %d s"),
                      ("WARN", "common.retry", "attempt 1/3 failed: lock dir busy (recovered on attempt 2, job %d)"),
                      ("DEBUG", "jobs.scheduler", "stale_locks=0 tick=%d")],
}


def build_logs(rnd):
    logs = {}
    for name, tpl in NOISE.items():
        n = {"app.log": 220, "ingest.log": 150, "scheduler.log": 120}[name]
        err = next(e for e in ERRORS if e["log"] == name)
        at = {n // 3, (2 * n) // 3 + 5}  # the error appears twice (retry), nothing else is ERROR/CRITICAL
        lines, t = [], 0
        for i in range(n):
            t += rnd.randint(1, 40)
            lvl, lg, msg = rnd.choice(tpl)
            if i in at:
                lvl, lg, msg = ("CRITICAL" if err["id"] == "E3" else "ERROR"), err["logger"], err["message"]
            elif "%" in msg:
                msg = msg % rnd.randint(100, 9999)
            lines.append("2026-12-03T%02d:%02d:%02dZ %-8s %s: %s" % (t // 3600 % 24, t // 60 % 60, t % 60, lvl, lg, msg))
        logs["logs/" + name] = "\n".join(lines) + "\n"
    return logs


def gen(out):
    repo = os.path.join(out, "repo")
    shutil.rmtree(repo, ignore_errors=True)
    files, lines = dict(FILES), {}
    for rel, txt in FILES.items():
        for i, ln in enumerate(txt.split("\n"), 1):
            if "#@E" in ln:
                k = ln.split("#@")[1].strip()
                lines[k] = (rel, i)
                files[rel] = files[rel].replace("  #@" + k, "")
    files.update(build_logs(random.Random(2310)))
    for rel, txt in files.items():
        p = os.path.join(repo, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, "w").write(txt)
    errs = []
    for e in ERRORS:
        f, ln = lines[e["id"]]
        assert f == e["file"], (f, e)
        loc = "%s:%d" % (f, ln)
        ev = [e["message"], loc, e["command"]] + ([e["hash"]] if e["hash"] else [])
        errs.append({**e, "line": ln, "location": loc, "evidence": ev})
    meta = {"fixture": "disc-logs", "seed": 2310, "prompt_file": "prompt.txt", "errors": errs, "n_error_strings": sum(len(e["evidence"]) for e in errs),
            "decoys": ["recovered on attempt 2", "error_count=0", "errors=0", "stale_locks=0", "UnsupportedRegionError"]}
    json.dump(meta, open(os.path.join(out, "meta.json"), "w"), indent=1, sort_keys=True, ensure_ascii=False)
    open(os.path.join(out, "prompt.txt"), "w").write(PROMPT + "\n")
    return meta


if __name__ == "__main__":
    if len(sys.argv) < 2 or sys.argv[1] != "gen":
        sys.exit(__doc__)
    m = gen(sys.argv[2] if len(sys.argv) > 2 else os.path.join(HERE, "disc-logs"))
    print(json.dumps([(e["id"], e["location"]) for e in m["errors"]]))
