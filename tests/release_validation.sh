#!/usr/bin/env bash
# Release validation (no model calls): isolated install scenarios against a throwaway CLAUDE_CONFIG_DIR.
# Covers: clean install, preexisting settings.json left intact, idempotent reinstall, upgrade rc.3 -> current,
# disable/enable, uninstall with/without --keep-data, rollback, statusline install/uninstall, doctor, invalid config,
# python missing. Never touches ~/.claude. Needs: claude >= 2.1.337, git, python3.
#   NEW_REF (default HEAD)   ref installed as the new version    RC3_REF (default: first commit that has 1.0.0-rc.3)
set -u
P="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
T="$(mktemp -d)"
trap 'rm -rf "$T"' EXIT
unset AAR_HOME CLAUDE_PLUGIN_DATA CLAUDE_PLUGIN_ROOT AAR_OFF
export CLAUDE_CONFIG_DIR="$T/cfg-base"; mkdir -p "$CLAUDE_CONFIG_DIR"   # never ~/.claude, not even for validate
NEW_REF="${NEW_REF:-HEAD}"
RC3_REF="${RC3_REF:-$(git -C "$P" log --reverse -S'1.0.0-rc.3' --format=%H -- plugin/.claude-plugin/plugin.json | head -1)}"
fails=0
step() { printf '\n== %s\n' "$1"; }
ok()   { printf 'ok   %s\n' "$1"; }
bad()  { printf 'FAIL %s\n' "$1"; fails=$((fails + 1)); }
chk()  { # chk <label> <cmd...>: passes when the command succeeds (output shown on failure)
  local label=$1; shift; local out; out=$("$@" 2>&1) && ok "$label" || { bad "$label"; printf '%s\n' "$out" | sed 's/^/     /'; }
}
run()  { local label=$1; shift; local out; out=$("$@" 2>&1); local rc=$?; [ $rc -eq 0 ] && ok "$label" || { bad "$label (rc=$rc)"; printf '%s\n' "$out" | sed 's/^/     /'; }; }
[ -n "$RC3_REF" ] || { echo "cannot resolve RC3_REF"; exit 2; }
mkdir -p "$T/rc3" "$T/new"
git -C "$P" archive "$RC3_REF" | tar -x -C "$T/rc3"
git -C "$P" archive "$NEW_REF" | tar -x -C "$T/new"
V_RC=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["version"])' "$T/rc3/plugin/.claude-plugin/plugin.json")
V_NEW=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["version"])' "$T/new/plugin/.claude-plugin/plugin.json")
echo "rc: $V_RC ($RC3_REF)   new: $V_NEW ($NEW_REF)"
[ "$V_RC" != "$V_NEW" ] && ok "two distinct versions" || { bad "versions equal"; exit 1; }

MKT="$T/mkt"   # one marketplace path whose content is swapped (what a real marketplace update sees)
set_mkt() { rm -rf "$MKT"; mkdir -p "$MKT"; cp -r "$1"/. "$MKT"/; }

newenv() { # newenv <name> [preexisting]: fresh config dir; with "pre", a settings.json with foreign content
  export CLAUDE_CONFIG_DIR="$T/cfg-$1"; mkdir -p "$CLAUDE_CONFIG_DIR"
  S="$CLAUDE_CONFIG_DIR/settings.json"; CACHE="$CLAUDE_CONFIG_DIR/plugins/cache/aar/aar"; D="$CLAUDE_CONFIG_DIR/plugins/data/aar-aar"
  if [ "${2:-}" = pre ]; then
    cat > "$S" <<'JSON'
{
  "permissions": {"allow": ["Bash(ls:*)"], "deny": ["Read(./.env)"], "defaultMode": "default"},
  "statusLine": {"type": "command", "command": "echo mystatus"},
  "enabledPlugins": {"other@othermkt": true},
  "env": {"FOO": "bar"},
  "model": "opus"
}
JSON
    cp "$S" "$T/settings.orig-$1"
  fi
}
# python helpers on settings.json
enabled() { python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("enabledPlugins",{}).get("aar@aar"))' "$S" 2>/dev/null; }
installed_v() { python3 -c 'import json,sys; print(",".join(sorted(e["version"] for v in json.load(open(sys.argv[1]))["plugins"].values() for e in v)))' "$CLAUDE_CONFIG_DIR/plugins/installed_plugins.json" 2>/dev/null; }
same_but_plugins() { # same_but_plugins <orig>: every key except enabledPlugins/extraKnownMarketplaces is equal; foreign plugin kept
  python3 - "$1" "$S" <<'PY'
import json, sys
a, b = (json.load(open(p)) for p in sys.argv[1:3])
drop = ("enabledPlugins", "extraKnownMarketplaces")
ka = {k: v for k, v in a.items() if k not in drop}; kb = {k: v for k, v in b.items() if k not in drop}
assert ka == kb, (ka, kb)
assert b.get("enabledPlugins", {}).get("other@othermkt") is True, b.get("enabledPlugins")
PY
}
hookcmd() { python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["hooks"]["SessionStart"][0]["hooks"][0]["command"])' "$1/hooks/hooks.json"; }
session_start() { # session_start <root>: runs the hook as Claude Code does; creates the data dir
  local root=$1 sid=${2:-t1}
  printf '{"session_id":"%s","cwd":"%s","hook_event_name":"SessionStart","source":"startup"}' "$sid" "$T" \
    | CLAUDE_PLUGIN_ROOT="$root" CLAUDE_PLUGIN_DATA="$D" bash -c "$(hookcmd "$root")"
}
root_of() { echo "$CACHE/$1"; }

step "validate"
# plugin/bin/ (aar on the Bash PATH) triggers one known warning ("claude.ai refuses a plugin with files in its bin/ folder"; Claude Code loads it): accepted, any other warning fails.
out=$(claude plugin validate "$P/plugin" --strict 2>&1); rc=$?
if [ $rc -eq 0 ] || { printf '%s' "$out" | grep -q 'Found 1 warning' && printf '%s' "$out" | grep -q 'bin: claude.ai refuses'; }; then ok "validate plugin --strict (only the known bin/ warning allowed)"; else bad "validate plugin --strict"; printf '%s\n' "$out" | head -20 | sed 's/^/     /'; fi
run "validate marketplace --strict" claude plugin validate "$P" --strict

step "1. clean install of $V_NEW"
newenv clean; set_mkt "$T/new"
run "marketplace add" claude plugin marketplace add "$MKT"
run "install" claude plugin install aar@aar -s user
[ "$(enabled)" = "True" ] && ok "enabled" || bad "enabled=$(enabled)"
[ "$(installed_v)" = "$V_NEW" ] && ok "installed version $V_NEW" || bad "installed: $(installed_v)"
out=$(session_start "$(root_of "$V_NEW")"); case $out in *"AAR agent runtime"*) ok "SessionStart injects the policy";; *) bad "no policy: ${out:0:100}";; esac
[ -f "$D/state/t1/state.json" ] && [ -x "$D/bin/aar" ] && ok "data dir populated (state, bin/aar)" || bad "data dir incomplete"
out=$(python3 "$D/bin/aar" status 2>&1); case $out in *"enabled=true cache=present"*) ok "aar status: enabled + cache";; *) bad "status: $out";; esac
chk "aar doctor passes" python3 "$D/bin/aar" doctor
python3 "$D/bin/aar" doctor | grep -q "^FAIL" && bad "doctor reported FAIL" || ok "doctor has no FAIL lines"
run "uninstall (cleanup)" claude plugin uninstall aar@aar -s user

step "2. preexisting settings.json (other plugin, permissions, statusLine) stays intact"
newenv pre pre; set_mkt "$T/new"
run "marketplace add" claude plugin marketplace add "$MKT"
run "install" claude plugin install aar@aar -s user
chk "install: foreign keys identical" same_but_plugins "$T/settings.orig-pre"
[ "$(enabled)" = "True" ] && ok "aar enabled" || bad "enabled=$(enabled)"
cp "$S" "$T/settings.afterinstall"
run "install again (idempotent)" claude plugin install aar@aar -s user
[ "$(installed_v)" = "$V_NEW" ] && ok "one installed entry, version $V_NEW" || bad "installed: $(installed_v)"
[ "$(ls "$CACHE" | wc -l)" = 1 ] && ok "one cache dir" || bad "cache dirs: $(ls "$CACHE")"
chk "reinstall: settings equal to after first install" python3 - "$T/settings.afterinstall" "$S" <<'PY'
import json, sys
assert json.load(open(sys.argv[1])) == json.load(open(sys.argv[2]))
PY
chk "reinstall: foreign keys identical" same_but_plugins "$T/settings.orig-pre"

step "3. disable / enable"
run "disable" claude plugin disable aar@aar
[ "$(enabled)" = "False" ] && ok "enabledPlugins false" || bad "after disable: $(enabled)"
chk "disable: foreign keys identical" same_but_plugins "$T/settings.orig-pre"
run "enable" claude plugin enable aar@aar
[ "$(enabled)" = "True" ] && ok "enabledPlugins true" || bad "after enable: $(enabled)"

step "4. statusline install/uninstall restores the previous statusLine"
session_start "$(root_of "$V_NEW")" >/dev/null
AARCLI=(python3 "$D/bin/aar")
cp "$S" "$T/settings.before-sl"
out=$("${AARCLI[@]}" statusline install --apply 2>&1); rc=$?
[ $rc -ne 0 ] && cmp -s "$S" "$T/settings.before-sl" && ok "install without --wrap refuses and leaves settings.json byte-identical" || bad "no-wrap install: rc=$rc"
run "install --wrap --apply" "${AARCLI[@]}" statusline install --wrap --apply
python3 -c 'import json,sys; c=json.load(open(sys.argv[1]))["statusLine"]["command"]; sys.exit(0 if "statusline" in c else 1)' "$S" && ok "statusLine now AAR's" || bad "statusLine not AAR's"
ls "$CLAUDE_CONFIG_DIR"/settings.json.aar-backup-* >/dev/null 2>&1 && [ -f "$CLAUDE_CONFIG_DIR/aar-statusline-previous.json" ] && ok "backup and previous statusLine stored next to settings.json" || bad "no backup next to settings.json"
run "uninstall" "${AARCLI[@]}" statusline uninstall
chk "previous statusLine restored; rest of settings intact" python3 - "$T/settings.before-sl" "$S" <<'PY'
import json, sys
a, b = (json.load(open(p)) for p in sys.argv[1:3])
assert a == b, (a, b)
PY
grep -q "echo mystatus" "$D/config.json" 2>/dev/null && bad "wrap_command left behind" || ok "wrap_command cleaned"
# clean settings (no statusLine): install then uninstall removes the key
newenv sl; set_mkt "$T/new"; claude plugin marketplace add "$MKT" >/dev/null 2>&1; claude plugin install aar@aar -s user >/dev/null 2>&1
session_start "$(root_of "$V_NEW")" >/dev/null
run "install --apply (no previous statusLine)" python3 "$D/bin/aar" statusline install --apply
run "uninstall (no previous statusLine)" python3 "$D/bin/aar" statusline uninstall
python3 -c 'import json,sys; sys.exit(1 if "statusLine" in json.load(open(sys.argv[1])) else 0)' "$S" && ok "statusLine key removed" || bad "statusLine still present"

step "5. uninstall with and without --keep-data"
newenv ud; set_mkt "$T/new"; claude plugin marketplace add "$MKT" >/dev/null 2>&1; claude plugin install aar@aar -s user >/dev/null 2>&1
session_start "$(root_of "$V_NEW")" >/dev/null; echo keep > "$D/marker"
run "uninstall --keep-data" claude plugin uninstall aar@aar -s user --keep-data
[ "$(cat "$D/marker" 2>/dev/null)" = keep ] && [ -d "$D/state" ] && ok "data kept (marker + state)" || bad "data lost with --keep-data"
[ "$(enabled)" = "None" ] && ok "enabledPlugins entry removed" || bad "after uninstall: $(enabled)"
run "reinstall" claude plugin install aar@aar -s user
[ "$(cat "$D/marker" 2>/dev/null)" = keep ] && ok "kept data visible after reinstall" || bad "marker gone after reinstall"
run "uninstall (default)" claude plugin uninstall aar@aar -s user
[ ! -e "$D/marker" ] && ok "data removed without --keep-data" || bad "data still present after plain uninstall"

step "6. upgrade $V_RC -> $V_NEW keeps data, then rollback to $V_RC"
newenv up pre; set_mkt "$T/rc3"
run "marketplace add (rc content)" claude plugin marketplace add "$MKT"
run "install rc" claude plugin install aar@aar -s user
[ "$(installed_v)" = "$V_RC" ] && ok "installed $V_RC" || bad "installed: $(installed_v)"
session_start "$(root_of "$V_RC")" >/dev/null; echo keep > "$D/marker"
set_mkt "$T/new"
run "marketplace update" claude plugin marketplace update aar
run "plugin update" claude plugin update aar@aar
[ "$(installed_v)" = "$V_NEW" ] && ok "upgraded to $V_NEW" || bad "after update: $(installed_v)"
[ "$(cat "$D/marker" 2>/dev/null)" = keep ] && [ -d "$D/state" ] && ok "data preserved across upgrade" || bad "data lost in upgrade"
out=$(session_start "$(root_of "$V_NEW")" t2); case $out in *"AAR agent runtime"*) ok "new version runs against the old data dir";; *) bad "new version failed on old data";; esac
chk "upgrade: foreign keys identical" same_but_plugins "$T/settings.orig-up"
set_mkt "$T/rc3"
run "marketplace update (rollback source)" claude plugin marketplace update aar
run "plugin update (rollback)" claude plugin update aar@aar
[ "$(installed_v)" = "$V_RC" ] && ok "rolled back to $V_RC" || bad "after rollback: $(installed_v)"
out=$(session_start "$(root_of "$V_RC")" t3); case $out in *"AAR agent runtime"*) ok "rc runs against the data written by the new version";; *) bad "rc failed on newer data";; esac
[ "$(cat "$D/marker" 2>/dev/null)" = keep ] && ok "data preserved across rollback" || bad "data lost in rollback"
chk "rollback: foreign keys identical" same_but_plugins "$T/settings.orig-up"

step "7. aar doctor and invalid config (hook stays fail-open)"
newenv cfg; set_mkt "$T/new"; claude plugin marketplace add "$MKT" >/dev/null 2>&1; claude plugin install aar@aar -s user >/dev/null 2>&1
session_start "$(root_of "$V_NEW")" >/dev/null
echo '{"budget_ops": "ocho", "zzz": 1}' > "$D/config.json"
out=$(python3 "$D/bin/aar" doctor 2>&1); case $out in *"config problems"*) ok "doctor reports the invalid config";; *) bad "doctor silent on invalid config: $out";; esac
out=$(session_start "$(root_of "$V_NEW")" t4); case $out in *"AAR agent runtime"*) ok "hook still injects the policy with an invalid config (defaults used)";; *) bad "hook failed with invalid config";; esac
echo '{broken' > "$D/config.json"
out=$(session_start "$(root_of "$V_NEW")" t5); rc=$?; [ $rc -eq 0 ] && ok "hook exits 0 with a corrupt config.json" || bad "hook rc=$rc"
rm -f "$D/config.json"

step "8. python missing: the hook exits 0 and prints nothing"
CMD=$(hookcmd "$(root_of "$V_NEW")"); EMPTY="$T/emptybin"; mkdir -p "$EMPTY"
out=$(printf '{"session_id":"np","cwd":"%s","hook_event_name":"SessionStart","source":"startup"}' "$T" \
      | env PATH="$EMPTY" CLAUDE_PLUGIN_ROOT="$(root_of "$V_NEW")" CLAUDE_PLUGIN_DATA="$D" "$(command -v bash)" -c "$CMD"); rc=$?
[ $rc -eq 0 ] && [ -z "$out" ] && ok "no python: exit 0, no output" || bad "no python: rc=$rc out=${out:0:80}"

printf '\n%s\n' "$([ $fails -eq 0 ] && echo 'ALL CHECKS PASSED' || echo "$fails CHECK(S) FAILED")"
[ $fails -eq 0 ]
