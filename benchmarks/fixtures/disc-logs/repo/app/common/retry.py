"""Retry helper: logs a WARN per failed attempt and re-raises after the last one."""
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
