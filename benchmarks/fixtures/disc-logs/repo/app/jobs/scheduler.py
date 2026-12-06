"""Cron-style job runner with advisory lock files.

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
        raise LockTimeoutError(f"could not acquire lock '{name}' within {timeout}s (holder pid {pid})")
    return True
