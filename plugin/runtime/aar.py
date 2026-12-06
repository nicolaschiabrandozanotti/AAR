#!/usr/bin/env python3
"""aar: CLI del Adaptive Agent Runtime. Uso: python3 "<plugin>/runtime/aar.py" <comando>. Python >= 3.9, solo stdlib."""
import sys
sys.dont_write_bytecode = True  # never write __pycache__ into the (read-only or versioned) plugin dir
import argparse
import json
import os
import shutil
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import aarlib as A  # noqa: E402

PLUGIN_KEY = "aar@aar"
ALLOW_TTL_MIN = 120


def flag(R, name):
    return os.path.exists(os.path.join(R, name))


def expiry(path):
    try:
        exp = float(open(path).read().strip())
    except (OSError, ValueError):
        return "off"
    return "off" if exp <= time.time() else "expira " + time.strftime("%F %T", time.localtime(exp))


def settings():
    return A.load_json(os.path.join(A.config_dir(), "settings.json"), {})


def plugin_state():
    """(enabled, cache present). enabled: True/False/None(unknown, key absent)."""
    ep = settings().get("enabledPlugins")
    en = ep.get(PLUGIN_KEY) if isinstance(ep, dict) else None
    cache = os.path.join(A.config_dir(), "plugins", "cache")
    present = any(os.path.isdir(os.path.join(cache, "aar", "aar", v)) for v in _ls(os.path.join(cache, "aar", "aar")))
    return en, present


def _ls(p):
    try:
        return os.listdir(p)
    except OSError:
        return []


def statusline_state():
    sl = settings().get("statusLine")
    cmd = sl.get("command") if isinstance(sl, dict) else None
    return ("statusline.py" in str(cmd)), cmd


def cmd_status(a):
    R = A.aar_home()
    print(f"AAR_HOME: {R}")
    print(f"OFF: {'on' if flag(R, 'OFF') else 'off'}  ALLOW_MAIN_EDIT: {expiry(os.path.join(R, 'ALLOW_MAIN_EDIT'))}")
    n = sum(os.path.isdir(os.path.join(R, "state", x)) for x in _ls(os.path.join(R, "state")))
    print(f"sessions: {n}")
    en, present = plugin_state()
    print(f"plugin {PLUGIN_KEY}: enabled={'unknown' if en is None else str(en).lower()} cache={'present' if present else 'MISSING'}")
    print("settings: statusline " + ("wired" if statusline_state()[0] else "NOT wired"))
    return 0


def cmd_onoff(a):
    f = os.path.join(A.aar_home(), "OFF")
    if a.cmd == "off":
        os.makedirs(os.path.dirname(f), exist_ok=True)
        open(f, "a").close()
        print("AAR OFF")
    else:
        try:
            os.remove(f)
        except FileNotFoundError:
            pass
        print("AAR ON")
    return 0


def cmd_edit(a):
    R = A.aar_home()
    f = os.path.join(R, "ALLOW_MAIN_EDIT")
    if a.sid:
        if not A.valid_sid(a.sid):
            print("invalid SID", file=sys.stderr)
            return 2
        f = os.path.join(R, "state", a.sid, "ALLOW_EDIT")
    if a.cmd == "allow-edit":
        os.makedirs(os.path.dirname(f), mode=0o700, exist_ok=True)
        A.atomic_write(f, str(int(time.time() + a.ttl * 60)))
        print(f"main edit ALLOWED for {a.ttl} min ({f})")
    else:
        try:
            os.remove(f)
        except FileNotFoundError:
            pass
        print(f"main edit DENIED ({f})")
    return 0


def get_path(d, key):
    for k in key.split("."):
        if not isinstance(d, dict) or k not in d:
            return None
        d = d[k]
    return d


def cmd_config(a):
    cfg, problems = A.load_config()
    path = A.user_config_path()
    if a.sub == "show":
        print(json.dumps(cfg, indent=1, ensure_ascii=False))
        print(f"# user override: {path}" + ("" if os.path.exists(path) else " (does not exist)"), file=sys.stderr)
        return 0
    if a.sub == "validate":
        for p in problems:
            print("ERROR " + p)
        print("config OK" if not problems else f"{len(problems)} problem(s) in {path}; invalid values are ignored")
        return 1 if problems else 0
    rc, msg = config_set(a.key, a.value)
    print(msg, file=sys.stderr if rc else sys.stdout)
    return rc


def config_set(key, raw):
    """Set one validated key in the user config. Returns (exit code, message); writes nothing on error."""
    path = A.user_config_path()
    try:
        user = json.load(open(path, encoding="utf-8")) if os.path.exists(path) else {}
        if not isinstance(user, dict):
            raise ValueError("the root must be a JSON object")
    except (OSError, ValueError) as e:
        return 1, f"config.json ilegible ({e}); corregilo o borralo antes de usar `config set`"
    try:
        v = A.parse_value(key, raw)
    except ValueError as e:
        return 2, f"ERROR {e}"
    cur = user
    ks = key.split(".")
    for k in ks[:-1]:
        cur = cur.setdefault(k, {})
        if not isinstance(cur, dict):
            return 2, f"ERROR {key}: conflicts with an existing value"
    cur[ks[-1]] = v
    errs = A.validate(user)
    if errs:  # whole file re-validated: ordering (abs_tokens) depends on the merged result
        return 2, "ERROR " + "; ".join(errs)
    merged = A.deep_merge(json.load(open(os.path.join(A.HERE, "defaults.json"), encoding="utf-8")), user)
    a_ = merged["abs_tokens"]
    if not a_["monitor"] < a_["warning"] < a_["critical"]:
        return 2, "ERROR abs_tokens: must satisfy monitor < warning < critical (counting default values)"
    os.makedirs(os.path.dirname(path), exist_ok=True)
    A.atomic_write(path, json.dumps(user, indent=1, ensure_ascii=False) + "\n")
    return 0, f"{key} = {json.dumps(v, ensure_ascii=False)}  ({path})"


def config_unset(key):
    path = A.user_config_path()
    user = A.load_json(path, {})
    cur = user
    ks = key.split(".")
    for k in ks[:-1]:
        cur = cur.get(k) if isinstance(cur, dict) else None
    if isinstance(cur, dict) and ks[-1] in cur:
        del cur[ks[-1]]
        A.atomic_write(path, json.dumps(user, indent=1, ensure_ascii=False) + "\n")


# ---- statusline install / uninstall (merges only the statusLine key of settings.json) ----
def _settings_path():
    return os.path.join(A.config_dir(), "settings.json")


def _read_settings():
    p = _settings_path()
    if not os.path.exists(p):
        return {}
    with open(p, encoding="utf-8") as f:
        v = json.load(f)
    if not isinstance(v, dict):
        raise ValueError("settings.json is not a JSON object")
    return v


def _write_settings(cfg, R):
    p = _settings_path()
    if os.path.exists(p):  # next to settings.json so it survives an uninstall that removes AAR_HOME
        shutil.copy2(p, p + ".aar-backup-" + time.strftime("%Y%m%d-%H%M%S"))
    os.makedirs(os.path.dirname(p), exist_ok=True)
    A.atomic_write(p, json.dumps(cfg, indent=2, ensure_ascii=False) + "\n")


def _prev_path():
    return os.path.join(A.config_dir(), "aar-statusline-previous.json")


def cmd_statusline_status():
    """Read-only: no shim install, no writes."""
    try:
        cur = _read_settings().get("statusLine")
    except (OSError, ValueError):
        cur = None
    cmd = cur.get("command") if isinstance(cur, dict) else None
    is_aar = bool(cmd) and "statusline.py" in str(cmd)
    wrapped = A.load_config()[0].get("statusline", {}).get("wrap_command") or None
    print(json.dumps({"command": cmd, "is_aar": is_aar, "wrapped_command": wrapped,
                      "previous_backup": os.path.exists(_prev_path()),
                      "would_wrap": bool(cmd) and not is_aar,
                      "preview": ("install would keep the current statusLine as statusline.wrap_command (--wrap)" if cmd and not is_aar
                                  else "install would add the AAR statusLine" if not is_aar else "AAR statusLine already installed")}, indent=1))
    return 0


def cmd_statusline_install(wrap, apply):
    R = A.aar_home()
    shim = A.install_shim(R, os.path.dirname(A.HERE)) if apply else A.shim_path(R)  # preview writes nothing
    new = {"type": "command", "command": f'python3 "{shim}"'}
    try:
        cfg = _read_settings()
    except (OSError, ValueError) as e:
        print(f"settings.json unreadable ({e}); nothing is touched", file=sys.stderr)
        return 1
    old = cfg.get("statusLine")
    mine = isinstance(old, dict) and old.get("command") == new["command"]
    other = old if old and not mine else None
    if other is not None and not wrap:
        print(f"A statusLine already exists: {json.dumps(other, ensure_ascii=False)}\n"
              "I will not replace it. Use --wrap to keep it as statusline.wrap_command (its output is prepended).", file=sys.stderr)
        return 1
    print(f"new statusLine: {json.dumps(new)}" + (f"\nthe current one becomes statusline.wrap_command: {other.get('command')}" if other else ""))
    if not apply:
        print("(preview; add --apply to write settings.json, with a backup next to settings.json)")
        return 0
    if mine:
        print("already installed")
        return 0
    prev_wrap = A.load_config()[0].get("statusline", {}).get("wrap_command") or ""
    os.makedirs(A.config_dir(), exist_ok=True)
    A.atomic_write(_prev_path(), json.dumps({"statusLine": other, "wrap_command": prev_wrap}))
    if other is not None:
        wc = other.get("command")
        if not isinstance(wc, str) or not wc:
            print("the current statusLine has no command; I cannot keep it", file=sys.stderr)
            return 1
        rc, msg = config_set("statusline.wrap_command", wc)
        if rc:
            print(msg, file=sys.stderr)
            return rc
    cfg["statusLine"] = new
    _write_settings(cfg, R)
    print("statusLine installed in " + _settings_path())
    return 0


def cmd_statusline_uninstall():
    R = A.aar_home()
    prev = A.load_json(_prev_path(), {})
    if not prev:
        print("no previous statusline recorded (nothing to restore)", file=sys.stderr)
        return 1
    try:
        cfg = _read_settings()
    except (OSError, ValueError) as e:
        print(f"settings.json unreadable ({e}); nothing is touched", file=sys.stderr)
        return 1
    cur = cfg.get("statusLine")
    if not (isinstance(cur, dict) and "bin" in str(cur.get("command")) and "statusline.py" in str(cur.get("command"))):
        print("the current statusLine is not AAR's; leaving it alone", file=sys.stderr)
        return 1
    if prev.get("statusLine"):
        cfg["statusLine"] = prev["statusLine"]
    else:
        cfg.pop("statusLine", None)
    _write_settings(cfg, R)
    if prev.get("wrap_command"):
        config_set("statusline.wrap_command", prev["wrap_command"])
    else:
        config_unset("statusline.wrap_command")
    os.remove(_prev_path())
    print("previous statusLine restored" if prev.get("statusLine") else "AAR statusLine removed")
    return 0


def cmd_doctor(a):
    R = A.aar_home()
    bad = 0

    def line(ok, msg, warn=False):
        nonlocal bad
        bad += (not ok and not warn)
        print(("OK   " if ok else "WARN " if warn else "FAIL ") + msg)

    v = sys.version_info
    line(v >= (3, 9), f"python {v.major}.{v.minor}.{v.micro} ({sys.executable}); required >= 3.9")
    cl = shutil.which("claude")
    if cl:
        try:
            out = subprocess.run([cl, "--version"], capture_output=True, text=True, timeout=10).stdout.strip()
        except Exception as e:
            out = f"error: {e}"
        line(True, f"claude {out} ({cl})")
    else:
        line(False, "claude is not in PATH (cannot verify the version; required >= 2.1.337)", warn=True)
    en, present = plugin_state()
    line(en is True, f"plugin {PLUGIN_KEY} enabled in settings.json: {'yes' if en else 'no' if en is False else 'no entry (installed with another scope?)'}", warn=en is None)
    line(present, "plugin in cache: " + ("present" if present else "not found in <config dir>/plugins/cache/aar/aar"), warn=True)
    try:
        os.makedirs(R, exist_ok=True)
        p = os.path.join(R, f".doctor.{os.getpid()}")
        open(p, "w").close()
        os.remove(p)
        line(True, f"AAR_HOME writable: {R}")
    except OSError as e:
        line(False, f"AAR_HOME not writable: {R} ({e})")
    _, problems = A.load_config()
    line(not problems, "user config valid" if not problems else "config problems: " + "; ".join(problems), warn=True)
    ok, cmd = statusline_state()
    line(ok, "AAR statusline configured" if ok else f"AAR statusline not configured (current statusLine.command: {cmd or 'none'})", warn=True)
    if not ok:
        print("     to enable it: aar statusline install [--wrap] --apply (preview without --apply)")
    line(not flag(R, "OFF"), "runtime active" if not flag(R, "OFF") else "runtime OFF (aar on to enable it)", warn=True)
    return 1 if bad else 0


_SL_ARGS = {"install": ("--wrap", "--apply"), "status": ("--json",), "uninstall": ()}
_SL_USAGE = ("usage: aar statusline                      render the statusline from JSON on stdin\n"
             "       aar statusline install [--wrap] [--apply]   preview (default) or write the AAR statusLine\n"
             "       aar statusline status [--json]\n"
             "       aar statusline uninstall")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="aar", description="Adaptive Agent Runtime")
    sp = ap.add_subparsers(dest="cmd", required=True)
    sp.add_parser("status").set_defaults(f=cmd_status)
    for c in ("on", "off"):
        sp.add_parser(c).set_defaults(f=cmd_onoff)
    for c in ("allow-edit", "deny-edit"):
        p = sp.add_parser(c)
        p.add_argument("sid", nargs="?")
        p.add_argument("--ttl", type=int, default=ALLOW_TTL_MIN, help="minutes (default 120)")
        p.set_defaults(f=cmd_edit)
    c = sp.add_parser("config")
    cs = c.add_subparsers(dest="sub", required=True)
    cs.add_parser("show")
    cs.add_parser("validate")
    s = cs.add_parser("set")
    s.add_argument("key")
    s.add_argument("value")
    c.set_defaults(f=cmd_config)
    sp.add_parser("metrics", help="token/cost/subagent metrics (see `aar metrics -h`)", add_help=False)
    sp.add_parser("doctor", help="no arguments: install checks; `context` / `cache`: read-only diagnostics").set_defaults(f=cmd_doctor)
    sp.add_parser("evidence", help="evidence pack for reviewers/auditors without a shell (see `aar evidence -h`)", add_help=False)
    sp.add_parser("learn", help="per-project observed facts: show [--json] | on | off | forget [--all|KEY]", add_help=False)
    sp.add_parser("handoff", help="prepare a checkpoint and the one-line resume text for a user-run /clear", add_help=False)
    sp.add_parser("ux", help="interactive UX backend: menu|settings|optimize|restore|lifecycle (see `aar ux -h`)", add_help=False)
    sp.add_parser("q", help="budgeted retrieval: exists|count|files|grep|def|refs|outline|range|map (see `aar q -h`)", add_help=False)
    sp.add_parser("statusline", help="no arguments: statusline (JSON on stdin); `install [--wrap] [--apply]` / `uninstall`")
    sp.add_parser("ctx", help="project context profile: inventory|plan|apply|validate|restore (see `aar ctx -h`)", add_help=False)
    sp.add_parser("profile", help="`profile apply economy|balanced|precision [--yes]` (project settings, reversible)", add_help=False)
    sp.add_parser("launch", help="`launch NAME [--print|--exec]`: claude command for a model/effort profile", add_help=False)
    sp.add_parser("fmt", help="`fmt [--format auto|json|toon|raw] [FILE|-]`: smallest lossless serialization of JSON", add_help=False)
    sp.add_parser("run", help="`run [--budget BYTES] [--raw] -- CMD...` / `run -c 'sh string'`: output compaction that keeps errors", add_help=False)
    sp.add_parser("raw", help="`raw show ID [--lines A-B] [--grep PAT]`: recover unfiltered output", add_help=False)
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] in (["fmt"], ["run"], ["raw"]):  # own argparse / raw argv: forward the rest untouched
        import runwrap
        import serialize
        return {"fmt": serialize.main, "run": runwrap.main, "raw": runwrap.raw_main}[argv[0]](argv[1:])
    if argv[:1] == ["metrics"]:  # own argparse: forward the rest untouched
        import metrics
        return metrics.main(argv[1:])
    if argv[:1] in (["learn"], ["handoff"]):
        import learn, handoff
        return (learn if argv[0] == "learn" else handoff).main(argv[1:])
    if argv[:1] == ["ux"]:
        import ux
        return ux.main(argv[1:])
    if argv[:1] == ["q"]:
        import retrieval
        return retrieval.main(argv[1:])
    if argv[:1] == ["evidence"]:
        import evidence
        return evidence.main(argv[1:])
    if argv[:1] in (["ctx"], ["launch"]) or argv[:1] == ["profile"]:  # `profile` the config key is set via `aar config set profile NAME`
        import profiles
        return profiles.main(argv)
    if argv[:1] == ["doctor"] and argv[1:2] in (["context"], ["cache"]):
        import doctor
        return doctor.main(argv[1:])
    if argv[:1] == ["statusline"]:
        if len(argv) == 1:
            import statusline
            return statusline.main()
        sub, rest = argv[1], argv[2:]
        if sub in ("-h", "--help") or (sub in _SL_ARGS and any(x in ("-h", "--help") for x in rest)):
            print(_SL_USAGE)
            return 0
        if sub not in _SL_ARGS or any(x not in _SL_ARGS[sub] for x in rest) or len(set(rest)) != len(rest):
            print(_SL_USAGE, file=sys.stderr)
            return 2
        if sub == "install":
            return cmd_statusline_install("--wrap" in rest, "--apply" in rest)
        return cmd_statusline_status() if sub == "status" else cmd_statusline_uninstall()
    a = ap.parse_args(argv)
    if a.cmd in ("allow-edit", "deny-edit") and a.ttl < 1:
        ap.error("--ttl must be an integer >= 1 (minutes)")
    return a.f(a)


if __name__ == "__main__":
    sys.exit(main())
