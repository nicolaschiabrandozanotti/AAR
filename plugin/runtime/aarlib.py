"""AAR shared helpers: paths, config, file locking, atomic writes. Stdlib only, Python >= 3.9."""
import glob
import json
import os
import re
import subprocess
import time

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN_ID = "aar-aar"  # <plugin>-<marketplace>: dir name Claude Code gives ${CLAUDE_PLUGIN_DATA}


# ---- paths ----
def config_dir():
    return os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude")


def aar_home():
    """$AAR_HOME > $CLAUDE_PLUGIN_DATA > <config dir>/plugins/data/aar-* (if it exists) > <config dir>/aar-data.
    The third step lets the CLI (run from a plain shell, where CLAUDE_PLUGIN_DATA is unset) find the dir the hooks use."""
    e = os.environ.get("AAR_HOME") or os.environ.get("CLAUDE_PLUGIN_DATA")
    if e:
        return e
    root = os.path.join(config_dir(), "plugins", "data")
    try:  # the exact dir name is Claude Code's choice (<plugin>-<marketplace>); accept any aar-* that holds state
        names = [PLUGIN_ID] + sorted(n for n in os.listdir(root) if n.startswith("aar-"))
        for n in names:
            if os.path.isdir(os.path.join(root, n, "state")) or n == PLUGIN_ID and os.path.isdir(os.path.join(root, n)):
                return os.path.join(root, n)
    except OSError:
        pass
    return os.path.join(config_dir(), "aar-data")


def valid_sid(sid):
    return bool(sid) and not any(c in sid for c in "/\\\0") and not sid.startswith(".")


def slug(cwd):
    """Claude Code's project dir name for a cwd."""
    return re.sub(r"[^A-Za-z0-9]", "-", cwd)


def main_checkout(cwd):
    """Main checkout of the repo containing cwd (a worktree maps to it via --git-common-dir); cwd itself if not a repo."""
    cwd = os.path.abspath(cwd)
    for flags in (["--path-format=absolute"], []):  # the flag needs git >= 2.31; without it a relative result is joined with cwd
        try:
            r = subprocess.run(["git", "-C", cwd, "rev-parse", *flags, "--git-common-dir"], capture_output=True, text=True, timeout=3)
            g = r.stdout.strip()
            if r.returncode == 0 and g:
                g = os.path.normpath(os.path.join(cwd, g))
                return os.path.dirname(g) if os.path.basename(g) == ".git" else cwd
        except (OSError, subprocess.SubprocessError):
            pass
    return cwd


def project_dirs(root, cwd):
    """Existing transcript dirs for cwd and its main checkout (memory lives in the same slug dir)."""
    out = []
    for c in (cwd, main_checkout(cwd)):
        for x in (c, os.path.realpath(c)):
            d = os.path.join(root, slug(x))
            if os.path.isdir(d) and d not in out:
                out.append(d)
    return out


def resolve_session(explicit, exists, cands, write=False):
    """Unified session resolution. exists(sid)->bool; cands()->list of plausible sids for this project/workspace.
    Order: explicit id (must exist) > CLAUDE_CODE_SESSION_ID (must exist; set but unmatched = unresolved) > the only candidate (read-only ops: write=True skips it) > unresolved. Never 'newest wins'.
    -> {"sid": str|None, "source": explicit|env|project|unknown, "candidates": [...], "reason": str}"""
    if explicit:
        ok = bool(re.fullmatch(r"[\w-]{1,64}", explicit)) and exists(explicit)
        return {"sid": explicit if ok else None, "source": "explicit", "candidates": [], "reason": "" if ok else "--session: malformed or unknown session id"}
    env = os.environ.get("CLAUDE_CODE_SESSION_ID", "")
    if re.fullmatch(r"[\w-]{1,64}", env):
        if exists(env):
            return {"sid": env, "source": "env", "candidates": [], "reason": ""}
        return {"sid": None, "source": "unknown", "candidates": [], "reason": "CLAUDE_CODE_SESSION_ID has no matching session; pass --session ID"}
    c = sorted(set(cands()))
    if write and c:
        return {"sid": None, "source": "unknown", "candidates": c[:5], "reason": "writing needs --session ID or CLAUDE_CODE_SESSION_ID (%d plausible sessions, none chosen by guess)" % len(c)}
    if len(c) == 1:
        return {"sid": c[0], "source": "project", "candidates": c, "reason": ""}
    return {"sid": None, "source": "unknown", "candidates": c[:5],
            "reason": "ambiguous: %d plausible sessions; pass --session ID" % len(c) if c else "no session found for this project; pass --session ID"}


# ---- atomic writes / reads ----
def atomic_write(path, text):
    """tmp + os.replace; replace is retried (Windows raises PermissionError while another process reads the target)."""
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    for i in range(6):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if i == 5:
                break
            time.sleep(0.02 * (i + 1))
    try:
        os.remove(tmp)
    except OSError:
        pass
    raise PermissionError(path)


def load_json(path, default):
    """JSON of the same type as `default`, else `default` (missing, corrupt or wrong type)."""
    try:
        with open(path, encoding="utf-8") as f:
            v = json.load(f)
        return v if isinstance(v, type(default)) else default
    except Exception:
        return default


# ---- locking ----
try:
    import fcntl
except ImportError:  # Windows
    fcntl = None
try:
    import msvcrt
except ImportError:  # POSIX
    msvcrt = None


class FileLock:
    """Exclusive lock with timeout. Backend: fcntl (POSIX), msvcrt (Windows), else an O_EXCL lockfile.
    `locked` is False when the timeout expired: callers must then skip state writes (fail-open)."""

    def __init__(self, path, timeout=1.0, backend=None):
        self.path, self.timeout, self.locked, self.f = path, timeout, False, None
        self.backend = backend or ("fcntl" if fcntl else "msvcrt" if msvcrt else "excl")

    def acquire(self):
        end = time.time() + self.timeout
        if self.backend == "excl":
            return self._excl(end)
        self.f = open(self.path, "a+")
        while True:
            try:
                if self.backend == "fcntl":
                    fcntl.flock(self.f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                else:
                    self.f.seek(0)
                    msvcrt.locking(self.f.fileno(), msvcrt.LK_NBLCK, 1)
                self.locked = True
                return self
            except OSError:
                if time.time() > end:
                    return self
                time.sleep(0.005)

    def _excl(self, end):
        lp = self.path + ".excl"
        while True:
            try:
                os.close(os.open(lp, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
                self.locked = True
                return self
            except FileExistsError:
                try:  # a holder that died leaves the file behind: older than 10 s is stale
                    if time.time() - os.path.getmtime(lp) > 10:
                        os.remove(lp)
                        continue
                except OSError:
                    pass
            except OSError:
                return self
            if time.time() > end:
                return self
            time.sleep(0.005)

    def release(self):
        if self.backend == "excl":
            if self.locked:
                try:
                    os.remove(self.path + ".excl")
                except OSError:
                    pass
        elif self.f:
            try:
                if self.backend == "msvcrt" and self.locked:
                    self.f.seek(0)
                    msvcrt.locking(self.f.fileno(), msvcrt.LK_UNLCK, 1)
                self.f.close()  # closing also drops the flock
            except OSError:
                pass
        self.locked, self.f = False, None


# ---- config ----
INT = "int"
SCHEMA = {  # key -> (type, min, max); prices/roles are validated by rule below
    "budget_ops": (INT, 1, 1000),
    "budget_tokens_est": (INT, 100, 10_000_000),
    "retention_days": (INT, 1, 3650),
    "abs_tokens.monitor": (INT, 1000, 10_000_000),
    "abs_tokens.warning": (INT, 1000, 10_000_000),
    "abs_tokens.critical": (INT, 1000, 10_000_000),
    "statusline.wrap_command": ("str", 0, 1000),
    "recall.enabled": ("bool", 0, 1),
    "recall.stale_turns": (INT, 1, 1000),
    "handoff.pending_turns": (INT, 1, 100),
    "reuse.max_context_tokens": (INT, 1000, 10_000_000),
    "loop_guard.threshold": (INT, 2, 20),
    "output_filter.enabled": ("bool", 0, 1),
    "output_filter.min_bytes": (INT, 4096, 10_000_000),
    "output_filter.head_lines": (INT, 1, 1000),
    "output_filter.tail_lines": (INT, 1, 1000),
    "output_filter.raw_retention_days": (INT, 1, 365),
    "retrieval.budget": (INT, 200, 1_000_000),
    "cache.cold_notice": ("bool", 0, 1),
    "reuse.cold_advisory": ("bool", 0, 1),
    "output_filter.raw_max_mb": (INT, 1, 1024),
    "learn.enabled": ("bool", 0, 1),
    "learn.expiry_days": (INT, 1, 365),
    "learn.min_evidence": (INT, 1, 100),
    "serialization.toon": ("bool", 0, 1),
    "serialization.toon_min_rows": (INT, 2, 10000),
    "run.enabled": ("bool", 0, 1),
    "run.budget": (INT, 500, 10_000_000),
    "lifecycle.cooldown_turns": (INT, 1, 50),
    "lifecycle.cooldown_minutes": (INT, 1, 240),
    "lifecycle.snooze_minutes": (INT, 5, 480),
    "lifecycle.growth_window": (INT, 2, 50),
    "_comment": ("str", 0, 2000), "communication_note": ("str", 0, 2000), "prices_note": ("str", 0, 2000), "roles_note": ("str", 0, 2000),  # documentation
}
EFFORTS = ("low", "medium", "high", "xhigh", "max")
PRICE_FIELDS = ("in", "out", "cache_read", "cache_write_5m", "cache_write_1h")
ROLES = ("scout", "researcher", "worker", "implementer", "reviewer", "auditor")
MODES = ("normal", "compact", "caveman", "caveman-lite", "precision")
PROFILES = ("economy", "balanced", "precision")


def _flat(d, pre=()):
    """Leaves of a nested dict as (path tuple, value)."""
    for k, v in d.items():
        if isinstance(v, dict) and v:
            yield from _flat(v, pre + (k,))
        else:
            yield pre + (k,), v


def check_value(p, v):
    """Error message for one config path (tuple) and value, or None if valid."""
    key = ".".join(p)
    if key in SCHEMA:
        t, lo, hi = SCHEMA[key]
        if t == INT:
            if isinstance(v, bool) or not isinstance(v, int):
                return f"{key}: must be an integer, got {v!r}"
            if not lo <= v <= hi:
                return f"{key}: out of range [{lo}, {hi}], got {v}"
        elif t == "bool":
            return None if isinstance(v, bool) else f"{key}: must be true or false, got {v!r}"
        elif not isinstance(v, str) or len(v) > hi:
            return f"{key}: must be text (max {hi} characters)"
        return None
    if key == "loop_guard.mode":
        return None if v in ("off", "record", "advisory") else f"{key}: must be off, record or advisory, got {v!r}"
    if key == "search_coach.mode":
        return None if v in ("off", "advisory") else f"{key}: must be off or advisory, got {v!r}"
    if key == "ux.protect":  # names the optimizer must never propose (hand-edited in config.json; not settable from the UI)
        ok = isinstance(v, list) and len(v) <= 100 and all(isinstance(x, str) and 0 < len(x) < 200 for x in v)
        return None if ok else f"{key}: must be a list of up to 100 non-empty names (< 200 chars)"
    if key == "ux.lang":
        return None if v in ("auto", "en", "es") else f"{key}: must be auto, en or es, got {v!r}"
    if key == "profile":
        return None if v in PROFILES else f"{key}: must be {', '.join(PROFILES)}, got {v!r}"
    if p[0] == "profiles" and len(p) in (2, 3) and p[1] in PROFILES:  # project settings written by `aar profile apply`
        if len(p) == 2:
            return None if v == {} else f"{key}: must be an object"
        ok = {"model": isinstance(v, str) and bool(v), "effortLevel": v in EFFORTS[:4], "subagentPromptCacheTtl": v in ("5m", "1h")}.get(p[2])
        return None if ok else f"{key}: invalid"
    if p[0] == "prices_usd_per_mtok":
        if len(p) == 2:
            return None if v == "N/A" else f"{key}: must be \"N/A\" or a prices object"
        if p[-1] in ("source", "date"):
            return None if isinstance(v, str) else f"{key}: must be text"
        if p[-1] in PRICE_FIELDS and (len(p) == 3 or (len(p) == 4 and p[2] == "tier_over_100k")):
            ok = isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0
            return None if ok else f"{key}: must be a number >= 0 (USD per million tokens), got {v!r}"
    elif p[0] == "communication" and len(p) == 3 and p[1] == "modes" and p[2] in ROLES + ("orchestrator",):
        return None if v in MODES else f"{key}: invalid mode {v!r}; use {'|'.join(MODES)} (compact is used)"
    elif p[0] == "roles" and len(p) == 3 and p[1] in ROLES:
        if p[2] == "model":
            return None if isinstance(v, str) and v else f"{key}: must be non-empty text"
        if p[2] == "effort":
            return None if v in EFFORTS else f"{key}: must be one of {', '.join(EFFORTS)}"
    return f"{key}: unknown key"


def validate(cfg):
    """List of error strings for a (user) config dict, including abs_tokens ordering."""
    errs = [e for p, v in _flat(cfg) if (e := check_value(p, v))]
    a = cfg.get("abs_tokens")
    if isinstance(a, dict) and not errs:
        vals = [a[n] for n in ("monitor", "warning", "critical") if n in a]
        if vals != sorted(vals) or len(set(vals)) != len(vals):
            errs.append("abs_tokens: must satisfy monitor < warning < critical")
    return errs


def deep_merge(a, b):
    out = dict(a)
    for k, v in b.items():
        out[k] = deep_merge(out[k], v) if isinstance(out.get(k), dict) and isinstance(v, dict) else v
    return out


def _drop_invalid(cfg):
    """Keep only valid leaves of a user config (a bad value never replaces a default)."""
    out = {}
    for p, v in _flat(cfg):
        if p[:2] == ("communication", "modes") and len(p) == 3 and p[2] in ROLES + ("orchestrator",) and v not in MODES:
            v = "compact"  # invalid mode: explicit, documented fallback (the error is still reported by validate)
            out.setdefault("communication", {}).setdefault("modes", {})[p[2]] = v
        elif check_value(p, v) is None:
            cur = out
            for x in p[:-1]:
                cur = cur.setdefault(x, {})
            cur[p[-1]] = v
    return out


def user_config_path():
    return os.path.join(aar_home(), "config.json")


def load_config():
    """(effective config, problems). defaults.json < AAR_HOME/config.json; invalid user values are ignored.
    Never raises: a broken defaults file degrades to hard-coded budgets."""
    d = load_json(os.path.join(HERE, "defaults.json"), {})
    problems = []
    try:
        with open(user_config_path(), encoding="utf-8") as f:
            u = json.load(f)
        if not isinstance(u, dict):
            raise ValueError("the root must be a JSON object")
    except FileNotFoundError:
        u = {}
    except (OSError, ValueError) as e:
        u, problems = {}, [f"config.json ilegible: {e}"]
    problems += validate(u)
    cfg = deep_merge(d, _drop_invalid(u))
    a = cfg.get("abs_tokens") or {}
    if not (a.get("monitor", 0) < a.get("warning", 1) < a.get("critical", 2)):  # merged ordering broken: use defaults
        cfg["abs_tokens"] = d.get("abs_tokens", {"monitor": 150000, "warning": 250000, "critical": 400000})
    return cfg, problems


def parse_value(key, raw):
    """CLI string -> typed value for `config set`; raises ValueError with a clear message."""
    t = SCHEMA.get(key, (None,))[0]
    if t == "bool":
        if raw.lower() in ("true", "1", "on", "yes"):
            return True
        if raw.lower() in ("false", "0", "off", "no"):
            return False
        raise ValueError(f"{key}: must be true or false, got {raw!r}")
    if t == INT:
        try:
            return int(raw)
        except ValueError:
            raise ValueError(f"{key}: must be an integer, got {raw!r}")
    if key.split(".")[0] == "prices_usd_per_mtok" and key.split(".")[-1] not in ("source", "date"):
        try:
            return float(raw)
        except ValueError:
            raise ValueError(f"{key}: must be a number, got {raw!r}")
    return raw


# ---- raw store (AAR_HOME/raw/<dir>/<id>.txt, 0600) ----
def raw_purge(days, root=None):
    root = root or os.path.join(aar_home(), "raw")
    cutoff = time.time() - days * 86400
    for sd in glob.glob(os.path.join(glob.escape(root), "*")):
        for f in glob.glob(os.path.join(glob.escape(sd), "*.txt")):
            try:
                if os.path.getmtime(f) < cutoff:
                    os.remove(f)
            except OSError:
                pass
        try:
            os.rmdir(sd)  # only succeeds when empty
        except OSError:
            pass


def raw_limits(max_mb=None, retention_days=None):
    if max_mb is None or retention_days is None:
        of = load_config()[0].get("output_filter", {})
        max_mb = of.get("raw_max_mb", 50) if max_mb is None else max_mb
        retention_days = of.get("raw_retention_days", 3) if retention_days is None else retention_days
    return max_mb, retention_days


def raw_dir(path):
    """Create the 0700 directories of a raw copy and return the one holding it."""
    sd = os.path.dirname(path)
    for dd in (os.path.dirname(sd), sd):
        os.makedirs(dd, mode=0o700, exist_ok=True)
        os.chmod(dd, 0o700)
    return sd


def _stale_stream(f):
    """`.stream.<pid>.tmp` (Spill's live file) is stale only when its owner pid is gone, however old or new it is."""
    try:
        os.kill(int(os.path.basename(f).split(".")[2]), 0)
    except ProcessLookupError:
        return True
    except (ValueError, IndexError, OSError):
        return False
    return False


def adopt_raw(tmp, path, max_mb, retention_days):
    """Move a finished temp file to `path` (0600) and apply retention/size limits to its directory. False = nothing stored."""
    try:
        os.replace(tmp, path)
        os.chmod(path, 0o600)
        sd, cap, cutoff, files = os.path.dirname(path), max_mb * 1024 * 1024, time.time() - retention_days * 86400, []
        for f in glob.glob(os.path.join(glob.escape(sd), "*.txt")) + glob.glob(os.path.join(glob.escape(sd), "*.tmp")) \
                + glob.glob(os.path.join(glob.escape(sd), ".stream.*.tmp")):
            try:
                st_ = os.stat(f)
            except OSError:
                continue
            if f != path and (_stale_stream(f) if os.path.basename(f).startswith(".stream.") else st_.st_mtime < cutoff):
                os.remove(f)
            elif f.endswith(".txt"):
                files.append((st_.st_mtime, f, st_.st_size))
        total = sum(x[2] for x in files)
        for _, f, size in sorted(files):  # oldest first; the new file is the newest, so it goes last (and only if alone it fits)
            if total <= cap or f == path:
                break
            try:
                os.remove(f)
                total -= size
            except OSError:
                pass
    except OSError:
        return False
    return True


def save_raw(path, text, max_mb=None, retention_days=None):
    """Atomically store the unfiltered output (tmp + os.replace, safe against concurrent identical writes), keep the dir under
    max_mb by deleting the oldest files, drop expired ones. False = nothing stored (do not filter). Limits default to output_filter.*."""
    max_mb, retention_days = raw_limits(max_mb, retention_days)
    data = text.encode("utf-8")
    if len(data) > max_mb * 1024 * 1024:
        return False
    tmp = f"{path}.{os.getpid()}.tmp"
    try:
        raw_dir(path)
        try:
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            return adopt_raw(tmp, path, max_mb, retention_days)
        finally:
            try:
                os.remove(tmp)
            except OSError:
                pass
    except OSError:
        return False


# ---- efficiency counters (AAR_HOME/eff.json: {mechanism: {eligible, applied, fallback, recovered, bytes_in, bytes_out, errors}}) ----
EFF_KEYS = ("eligible", "applied", "fallback", "recovered", "bytes_in", "bytes_out", "errors")


def eff_bump(mech, once=None, lock_s=3.0, **counts):
    """Add integer counts under one lock + atomic write. `once` = a key (e.g. a raw id): counts are added only the first time that key
    is seen for this mechanism (keys live in eff.json under "_seen", newest 500 kept). Fail-open: False when the lock or write fails.
    `lock_s` = max wait for the lock: hooks pass 0.2 (skip the bump on contention), the CLI keeps 3 s."""
    counts = {k: int(v) for k, v in counts.items() if k in EFF_KEYS and v}
    if not counts:
        return True
    path = os.path.join(aar_home(), "eff.json")
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        lk = FileLock(path + ".lock", timeout=lock_s).acquire()
        try:
            if not lk.locked:
                return False
            d = load_json(path, {})
            if once:
                seen = d["_seen"] if isinstance(d.get("_seen"), dict) else {}
                if f"{mech}:{once}" in seen:
                    return True
                seen[f"{mech}:{once}"] = time.time()
                d["_seen"] = dict(sorted(seen.items(), key=lambda kv: kv[1] if isinstance(kv[1], (int, float)) else 0)[-500:])
            m = d[mech] if isinstance(d.get(mech), dict) else d.setdefault(mech, {})
            for k, v in counts.items():
                m[k] = int(m.get(k, 0)) + v
            atomic_write(path, json.dumps(d, sort_keys=True))
        finally:
            lk.release()
        return True
    except (OSError, ValueError, TypeError):
        return False


# ---- stable statusline shim ----
def shim_path(home):
    return os.path.join(home, "bin", "statusline.py")


def install_shim(home, plugin_root):
    """AAR_HOME/plugin_root = current plugin root; AAR_HOME/bin/{statusline.py,aar} = shims that run the runtime found there.
    The settings.json statusLine command points at the shim, so it does not change with the plugin version."""
    os.makedirs(os.path.join(home, "bin"), exist_ok=True)
    root = os.path.abspath(plugin_root)
    if load_text(os.path.join(home, "plugin_root")) != root:
        atomic_write(os.path.join(home, "plugin_root"), root)
    for src, name in (("shim_statusline.py", "statusline.py"), ("shim_aar.py", "aar")):
        with open(os.path.join(HERE, src), encoding="utf-8") as f:
            code = f.read()
        dst = os.path.join(home, "bin", name)
        if load_text(dst) != code:
            atomic_write(dst, code)
        if name == "aar" and not os.access(dst, os.X_OK):
            os.chmod(dst, 0o755)
    return shim_path(home)


def load_text(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return None
