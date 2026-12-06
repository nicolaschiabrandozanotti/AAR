#!/usr/bin/env python3
"""make_s6_plan.py WORK OUT [--settings ~/.claude/settings.json] [--template FILE]: S6 plan for `aar ctx apply` (read-only on settings.json)."""
import json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))


def build(work, settings, template):
    plan = json.load(open(template, encoding="utf-8"))
    work = os.path.abspath(work)
    plan["cwd"], plan["target"] = work, os.path.join(work, ".claude", "settings.local.json")
    installed = (json.load(open(settings, encoding="utf-8")).get("enabledPlugins") or {})
    for short in plan.pop("plugins_to_disable"):
        ids = [k for k in installed if k.split("@")[0] == short]
        if len(ids) != 1:
            raise SystemExit(f"plugin {short!r}: expected exactly one id in settings.json, found {ids}")
        if "security" in ids[0].lower() or short == "aar":
            raise SystemExit(f"refusing protected plugin {ids[0]}")
        plan["changes"].append({"key": f"enabledPlugins.{ids[0]}", "path": ["enabledPlugins", ids[0]], "value": False, "reason": "S6 hand-written profile"})
    return plan


def main(argv):
    a = [x for x in argv[1:]]
    settings = os.path.expanduser(opt_get(a, "--settings", "~/.claude/settings.json"))
    template = opt_get(a, "--template", os.path.join(HERE, "s6_plan.template.json"))
    if len(a) != 2:
        sys.exit("usage: make_s6_plan.py WORK OUT [--settings FILE] [--template FILE]")
    with open(a[1], "w", encoding="utf-8") as f:
        json.dump(build(a[0], settings, template), f, indent=1)
    return 0


def opt_get(a, k, d):
    if k not in a:
        return d
    i = a.index(k)
    v = a[i + 1]
    del a[i:i + 2]
    return v


if __name__ == "__main__":
    sys.exit(main(sys.argv))
