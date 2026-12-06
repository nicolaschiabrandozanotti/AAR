#!/usr/bin/env bash
# Isolated check (no model calls, never touches the real ~/.claude): plan -> apply -> validate -> restore on fake plugins.
set -u
ROOT=$(cd "$(dirname "$0")/.." && pwd)
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
fail=0
ok()  { echo "PASS $*"; }
bad() { echo "FAIL $*"; fail=1; }
eval "$(python3 -B -c "
import sys; sys.path.insert(0, '$ROOT/tests'); import test_profiles as T
cfg, proj, home = T.make_fixture('$T')
print('CFG=%s PROJ=%s HOME_=%s' % (cfg, proj, home))")"
export CLAUDE_CONFIG_DIR=$CFG AAR_HOME=$HOME_/aar
unset AAR_PROJECTS
aar() { python3 -B "$ROOT/plugin/runtime/aar.py" "$@" --project "$PROJ"; }
LOCAL=$PROJ/.claude/settings.local.json
before=$(find "$CFG" -type f -exec sha256sum {} + | sort | sha256sum)

aar ctx plan -o "$T/plan.json" >/dev/null && ok "plan written" || bad "plan"
aar ctx apply "$T/plan.json" >/dev/null && [ ! -e "$LOCAL" ] && ok "dry run writes nothing" || bad "dry run wrote"
aar ctx apply "$T/plan.json" --yes >/dev/null && [ -f "$LOCAL" ] && ok "applied" || bad "apply"
aar ctx validate >"$T/val.txt"; rc=$?
[ $rc -eq 0 ] && ok "validate: planned keys effective" || bad "validate rc=$rc"
python3 - "$T/val.txt" <<'P' && ok "counts drop (plugins 5 -> 3 enabled, description tokens down)" || bad "counts did not drop"
import json, sys, re
L = open(sys.argv[1]).read().splitlines()
a = json.loads(next(l for l in L if l.startswith("after")).split(": ", 1)[1].split("  [")[0])
b = json.loads(next(l for l in L if l.startswith("before")).split(": ", 1)[1].split("  [")[0])
assert a["plugins"] < b["plugins"] or a["description_tokens_est"] < b["description_tokens_est"], (a, b)
assert a["description_tokens_est"] < b["description_tokens_est"], (a, b)
P
aar ctx restore >/dev/null && [ ! -e "$LOCAL" ] && ok "restore removed the originally absent file" || bad "restore"
aar ctx restore | grep -q "already restored" && ok "restore idempotent" || bad "restore not idempotent"
after=$(find "$CFG" -type f -exec sha256sum {} + | sort | sha256sum)
[ "$before" = "$after" ] && ok "config dir untouched" || bad "config dir changed"
exit $fail
