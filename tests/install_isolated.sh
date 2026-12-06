#!/usr/bin/env bash
# Isolated install test (no model calls): marketplace add, install, cache contents, disable/enable, hook run from
# the cache, CLI discovery of the data dir, uninstall, re-install (idempotency). Uses a throwaway CLAUDE_CONFIG_DIR.
# Needs: claude >= 2.1.337 and python3 in PATH. Exit 0 = all checks passed.
set -u
P="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
T="$(mktemp -d)"
trap 'rm -rf "$T"' EXIT
export CLAUDE_CONFIG_DIR="$T/cfg"
mkdir -p "$CLAUDE_CONFIG_DIR"
unset AAR_HOME CLAUDE_PLUGIN_DATA CLAUDE_PLUGIN_ROOT
fails=0
step() { printf '\n== %s\n' "$1"; }
ok()   { printf 'ok   %s\n' "$1"; }
bad()  { printf 'FAIL %s\n' "$1"; fails=$((fails + 1)); }
run()  { # run <label> <cmd...>: show output, fail on non-zero
  local label=$1; shift
  local out; out=$("$@" 2>&1); local rc=$?
  printf '%s\n' "$out" | sed 's/^/     /'
  [ $rc -eq 0 ] && ok "$label" || bad "$label (rc=$rc)"
}
enabled() { python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("enabledPlugins",{}).get("aar@aar"))' "$CLAUDE_CONFIG_DIR/settings.json" 2>/dev/null; }
CACHE="$CLAUDE_CONFIG_DIR/plugins/cache/aar/aar"

step "validate"
# plugin/bin/ (aar on the Bash PATH) triggers one known warning ("claude.ai refuses a plugin with files in its bin/ folder"; Claude Code loads it): accepted, any other warning fails.
out=$(claude plugin validate "$P/plugin" --strict 2>&1); rc=$?
if [ $rc -eq 0 ] || { printf '%s' "$out" | grep -q 'Found 1 warning' && printf '%s' "$out" | grep -q 'bin: claude.ai refuses'; }; then ok "validate plugin --strict (only the known bin/ warning allowed)"; else bad "validate plugin --strict"; printf '%s\n' "$out" | head -20 | sed 's/^/     /'; fi
run "validate marketplace --strict" claude plugin validate "$P" --strict

step "marketplace add + install"
run "marketplace add" claude plugin marketplace add "$P"
run "install (user scope)" claude plugin install aar@aar -s user
[ "$(enabled)" = "True" ] && ok "settings.json enabledPlugins aar@aar = true" || bad "enabledPlugins after install: $(enabled)"
V=$(ls "$CACHE" 2>/dev/null | head -1)
[ -n "$V" ] && ok "cache version dir: $V" || bad "no cache dir under $CACHE"
for f in .claude-plugin/plugin.json hooks/hooks.json runtime/aar_hook.py runtime/aar.py runtime/aarlib.py runtime/statusline.py \
         runtime/metrics.py runtime/serialize.py runtime/runwrap.py runtime/retrieval.py runtime/profiles.py runtime/learn.py runtime/handoff.py runtime/doctor.py runtime/policy.md runtime/policy-detail.md runtime/defaults.json agents/scout.md agents/auditor.md bin/aar; do
  [ -f "$CACHE/$V/$f" ] && ok "cached $f" || bad "missing in cache: $f"
done

step "hook run from the cache (what Claude Code executes), state in CLAUDE_PLUGIN_DATA"
ROOT="$CACHE/$V"
DATA="$CLAUDE_CONFIG_DIR/plugins/data/aar-aar"
CMD=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["hooks"]["SessionStart"][0]["hooks"][0]["command"])' "$ROOT/hooks/hooks.json")
out=$(printf '{"session_id":"t1","cwd":"%s","hook_event_name":"SessionStart","source":"startup"}' "$T" \
      | CLAUDE_PLUGIN_ROOT="$ROOT" CLAUDE_PLUGIN_DATA="$DATA" bash -c "$CMD")
case $out in *"AAR agent runtime"*"$ROOT/runtime/policy-detail.md"*) ok "SessionStart injects policy with resolved detail path";; *) bad "policy not injected: ${out:0:200}";; esac
[ -f "$DATA/state/t1/state.json" ] && ok "state written under CLAUDE_PLUGIN_DATA" || bad "no state in $DATA"
[ "$(cat "$DATA/plugin_root" 2>/dev/null)" = "$ROOT" ] && ok "SessionStart stored plugin_root" || bad "plugin_root not stored"
[ -f "$DATA/bin/statusline.py" ] && ok "statusline shim installed in AAR_HOME/bin" || bad "no shim"
[ -x "$DATA/bin/aar" ] && python3 "$DATA/bin/aar" status | grep -q "AAR_HOME: $DATA" && ok "stable CLI AAR_HOME/bin/aar works" || bad "no stable CLI"
out=$(printf '{"session_id":"t1","context_window":{"used_percentage":5}}' | env -u AAR_HOME -u CLAUDE_PLUGIN_DATA python3 "$DATA/bin/statusline.py")
case $out in *"CTX 5%"*) ok "shim runs the cached runtime: $out";; *) bad "shim output: $out";; esac
out=$(printf '{"session_id":"t1","hook_event_name":"SubagentStart","agent_id":"a1","agent_type":"aar:reviewer"}' \
      | CLAUDE_PLUGIN_ROOT="$ROOT" CLAUDE_PLUGIN_DATA="$DATA" bash -c "$CMD")
case $out in *"Response mode: compact"*) ok "SubagentStart injects the role mode";; *) bad "no mode block: ${out:0:120}";; esac
run "aar status finds the plugin data dir without env" python3 "$ROOT/runtime/aar.py" status
python3 "$ROOT/runtime/aar.py" status | grep -q "AAR_HOME: $DATA" && ok "CLI resolves AAR_HOME to the plugin data dir" || bad "CLI AAR_HOME mismatch"
python3 "$ROOT/runtime/aar.py" status | grep -q "enabled=true cache=present" && ok "CLI sees plugin enabled + cache present" || bad "CLI plugin state"
run "aar doctor" python3 "$ROOT/runtime/aar.py" doctor
[ -x "$CACHE/$V/bin/aar" ] && ok "cached bin/aar is executable" || bad "bin/aar not executable in cache"
out=$(cd "$T" && "$CACHE/$V/bin/aar" fmt - <<<'{"a":1}' 2>&1); [ "$out" = '{"a":1}' ] && ok "cached bin/aar runs (fmt)" || bad "cached bin/aar: ${out:0:100}"
out=$(cd "$T" && "$CACHE/$V/bin/aar" run -- true 2>&1); rc=$?; [ $rc -eq 2 ] && ok "aar run is off by default" || bad "aar run default rc=$rc: ${out:0:120}"
run "enable aar run (config set)" "$CACHE/$V/bin/aar" config set run.enabled true
out=$(cd "$T" && "$CACHE/$V/bin/aar" run -- sh -c 'echo hi; exit 3' 2>&1); rc=$?; [ $rc -eq 3 ] && ok "aar run keeps the exit code" || bad "aar run rc=$rc"


step "disable / enable"
run "disable" claude plugin disable aar@aar
[ "$(enabled)" = "False" ] && ok "enabledPlugins = false" || bad "after disable: $(enabled)"
run "enable" claude plugin enable aar@aar
[ "$(enabled)" = "True" ] && ok "enabledPlugins = true" || bad "after enable: $(enabled)"

step "install is idempotent"
run "install again (already installed)" claude plugin install aar@aar -s user
[ "$(enabled)" = "True" ] && ok "still enabled" || bad "after re-install: $(enabled)"

step "uninstall"
run "uninstall" claude plugin uninstall aar@aar -s user
[ "$(enabled)" = "None" ] && ok "enabledPlugins entry removed" || bad "after uninstall: $(enabled)"
[ -d "$DATA" ] && echo "     note: $DATA exists after uninstall (Claude Code removes it only when no --keep-data is absent and it created it)"
[ ! -d "$CACHE/$V" ] && ok "cache version dir removed" || echo "     note: cache dir still present after uninstall (Claude Code keeps orphaned versions for a grace period)"

step "re-install after uninstall"
run "install" claude plugin install aar@aar -s user
[ "$(enabled)" = "True" ] && ok "enabled again" || bad "after reinstall: $(enabled)"
run "uninstall (cleanup)" claude plugin uninstall aar@aar -s user
run "marketplace remove" claude plugin marketplace remove aar

printf '\n%s\n' "$([ $fails -eq 0 ] && echo 'ALL CHECKS PASSED' || echo "$fails CHECK(S) FAILED")"
exit $((fails > 0))
