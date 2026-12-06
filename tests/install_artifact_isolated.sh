#!/usr/bin/env bash
# Install / upgrade / rollback from versioned release artifacts (scripts/install-from-artifact.sh), no model calls.
# Throwaway CLAUDE_CONFIG_DIR, releases dir and build output; never touches ~/.claude or dist/. Builds the artifacts with
# scripts/build-release.sh from git refs (committed files only).  OLD_REF (default v1.1.0)  NEW_REF (default HEAD)
# Needs: claude >= 2.1.337, git, python3. Exit 0 = all checks passed.
set -u
P="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
T="$(mktemp -d)"
trap 'chmod -R u+w "$T" 2>/dev/null; rm -rf "$T"' EXIT
export CLAUDE_CONFIG_DIR="$T/cfg"; mkdir -p "$CLAUDE_CONFIG_DIR"
unset AAR_HOME CLAUDE_PLUGIN_DATA CLAUDE_PLUGIN_ROOT
export AAR_RELEASES_DIR="$T/releases" OUT_DIR="$T/dist"
OLD_REF="${OLD_REF:-v1.1.0}"; NEW_REF="${NEW_REF:-HEAD}"
INS="$P/scripts/install-from-artifact.sh"
fails=0
step() { printf '\n== %s\n' "$1"; }
ok()   { printf 'ok   %s\n' "$1"; }
bad()  { printf 'FAIL %s\n' "$1"; fails=$((fails + 1)); }
run()  { local label=$1; shift; local out; out=$("$@" 2>&1); local rc=$?; [ $rc -eq 0 ] && ok "$label" || { bad "$label (rc=$rc)"; printf '%s\n' "$out" | sed 's/^/     /'; }; }
refuse() { local label=$1; shift; local out; out=$("$@" 2>&1); local rc=$?; [ $rc -ne 0 ] && ok "$label (refused: ${out##*$'\n'})" || { bad "$label was NOT refused"; }; }
# installed <version>: installed_plugins.json of THIS config dir says aar@aar is that version, from this config's cache, never from the dev worktree
installed() {
  python3 - "$CLAUDE_CONFIG_DIR" "$1" "$AAR_RELEASES_DIR" "$P" <<'PY'
import json, sys
cfg, want, rel, dev = sys.argv[1:5]
d = json.load(open(cfg + "/plugins/installed_plugins.json"))
e = d["plugins"]["aar@aar"]
assert len(e) == 1, e
e = e[0]
assert e["version"] == want, ("version", e["version"], want)
assert e["installPath"].startswith(cfg + "/plugins/cache/"), ("installPath", e["installPath"])
assert e["installPath"].rstrip("/").endswith(want), ("installPath", e["installPath"])
assert json.load(open(e["installPath"] + "/.claude-plugin/plugin.json"))["version"] == want
m = json.load(open(cfg + "/plugins/known_marketplaces.json"))["aar"]
assert json.dumps(m["source"]).count(rel + "/" + want), ("marketplace source", m["source"])
for f in ("plugins/installed_plugins.json", "plugins/known_marketplaces.json", "settings.json"):
    try:
        assert dev not in open(cfg + "/" + f).read(), ("dev worktree referenced in " + f)
    except FileNotFoundError:
        pass
print(e["version"], e["installPath"])
PY
}

step "build artifacts (isolated output $OUT_DIR)"
for ref in "$OLD_REF" "$NEW_REF"; do run "build $ref" "$P/scripts/build-release.sh" "$ref"; done
VOLD=$(git -C "$P" show "$OLD_REF:plugin/.claude-plugin/plugin.json" | python3 -c 'import json,sys; print(json.load(sys.stdin)["version"])')
VNEW=$(git -C "$P" show "$NEW_REF:plugin/.claude-plugin/plugin.json" | python3 -c 'import json,sys; print(json.load(sys.stdin)["version"])')
echo "old: $VOLD   new: $VNEW"
[ "$VOLD" != "$VNEW" ] && ok "two distinct versions" || { bad "versions equal"; exit 1; }
AOLD="$OUT_DIR/$VOLD/adaptive-agent-runtime-$VOLD.tar.gz"; ANEW="$OUT_DIR/$VNEW/adaptive-agent-runtime-$VNEW.tar.gz"

step "safety checks before anything is applied"
out=$("$INS" --tarball "$AOLD" 2>&1); rc=$?
[ $rc -eq 0 ] && [ ! -e "$AAR_RELEASES_DIR" ] && [ ! -e "$CLAUDE_CONFIG_DIR/plugins/installed_plugins.json" ] && ok "dry run prints the plan and changes nothing" || bad "dry run changed something (rc=$rc)"
case $out in *"$AAR_RELEASES_DIR/$VOLD"*"dry run"*) ok "plan names the release dir";; *) bad "plan: $out";; esac
mkdir "$T/tamper"; cp "$AOLD" "$T/tamper/"; printf '%064d  adaptive-agent-runtime-%s.tar.gz\n' 0 "$VOLD" > "$T/tamper/SHA256SUMS"
refuse "bad checksum" "$INS" --tarball "$T/tamper/adaptive-agent-runtime-$VOLD.tar.gz" --apply
[ ! -e "$AAR_RELEASES_DIR/$VOLD" ] && ok "nothing extracted after a bad checksum" || bad "extracted despite bad checksum"
refuse "unlisted artifact" "$INS" --tarball "$AOLD" --sums "$OUT_DIR/$VNEW/SHA256SUMS" --apply
refuse "--switch to a release that is not extracted" "$INS" --switch "$VOLD" --apply

step "install $VOLD from artifact"
run "install $VOLD" "$INS" --tarball "$AOLD" --apply
installed "$VOLD" >/dev/null && ok "installed_plugins.json: $VOLD from the cache of this config, dev worktree not referenced" || { bad "installed state after install"; installed "$VOLD" 2>&1 | tail -3; }
refuse "overwriting the existing release" "$INS" --tarball "$AOLD" --apply
DATA="$CLAUDE_CONFIG_DIR/plugins/data/aar-aar"; mkdir -p "$DATA"; echo keep > "$DATA/marker"

step "upgrade to $VNEW"
run "upgrade" "$INS" --tarball "$ANEW" --apply
installed "$VNEW" >/dev/null && ok "installed: $VNEW" || { bad "installed state after upgrade"; installed "$VNEW" 2>&1 | tail -3; }
[ "$(cat "$DATA/marker" 2>/dev/null)" = keep ] && ok "data directory kept across the upgrade" || bad "data directory lost on upgrade"
[ -d "$AAR_RELEASES_DIR/$VOLD" ] && [ -d "$AAR_RELEASES_DIR/$VNEW" ] && ok "both releases kept side by side" || bad "releases dir content"

step "roll back to $VOLD (no git, no re-extract)"
run "rollback" "$INS" --switch "$VOLD" --apply
installed "$VOLD" >/dev/null && ok "installed: $VOLD again" || { bad "installed state after rollback"; installed "$VOLD" 2>&1 | tail -3; }
[ "$(cat "$DATA/marker" 2>/dev/null)" = keep ] && ok "data directory kept across the rollback" || bad "data directory lost on rollback"
run "roll forward" "$INS" --switch "$VNEW" --apply
installed "$VNEW" >/dev/null && ok "installed: $VNEW again" || bad "installed state after roll forward"

step "a failing switch says the plugin is uninstalled and how to get back"
mkdir -p "$AAR_RELEASES_DIR/9.9.9/.claude-plugin"; echo '{ not json' > "$AAR_RELEASES_DIR/9.9.9/.claude-plugin/marketplace.json"
out=$("$INS" --switch 9.9.9 --apply 2>&1); rc=$?
[ $rc -ne 0 ] && ok "broken release: non-zero exit" || bad "broken release was accepted"
case $out in *UNINSTALLED*"--switch $VNEW"*"--apply"*) ok "message names the state and the reinstall command for $VNEW";; *) bad "recovery hint missing: $out";; esac
run "recover with the printed command" "$INS" --switch "$VNEW" --releases-dir "$AAR_RELEASES_DIR" --scope user --apply
installed "$VNEW" >/dev/null && ok "installed: $VNEW after recovery" || bad "installed state after recovery"

step "bin/aar from the extracted $VNEW artifact (no working tree, no installed plugin)"
mkdir "$T/x"; tar -xzf "$ANEW" -C "$T/x"; X=$(echo "$T"/x/*/plugin)
[ -x "$X/bin/aar" ] && ok "bin/aar keeps the executable bit in the tarball" || bad "bin/aar not executable after extraction"
if [ "$VNEW" != 1.1.1 ] && [ "$VNEW" != 1.1.0 ]; then
  for f in serialize runwrap retrieval profiles learn handoff doctor; do [ -f "$X/runtime/$f.py" ] && ok "artifact ships runtime/$f.py" || bad "artifact lacks runtime/$f.py"; done
  out=$(cd "$T" && env -i PATH="$PATH" AAR_HOME="$T/xhome" "$X/bin/aar" run -- true 2>&1); rc=$?
  [ $rc -eq 2 ] && ok "extracted bin/aar run is off by default" || bad "extracted bin/aar run default rc=$rc: ${out:0:120}"
  run "enable aar run in the isolated home" env -i PATH="$PATH" AAR_HOME="$T/xhome" "$X/bin/aar" config set run.enabled true
  out=$(cd "$T" && env -i PATH="$PATH" AAR_HOME="$T/xhome" "$X/bin/aar" run -- sh -c 'echo out; echo err >&2; exit 3' 2>&1); rc=$?
  [ $rc -eq 3 ] && ok "extracted bin/aar run keeps exit code 3" || bad "extracted bin/aar run rc=$rc: ${out:0:120}"
  out=$(cd "$T" && env -i PATH="$PATH" AAR_HOME="$T/xhome" "$X/bin/aar" q count VNEW_NONE_XYZ "$T/x" 2>&1); case $out in *"Traceback"*) bad "aar q from artifact: ${out:0:120}";; *) ok "extracted bin/aar q runs";; esac
fi

step "cleanup"
run "uninstall" claude plugin uninstall aar@aar -s user
run "marketplace remove" claude plugin marketplace remove aar

printf '\n%s\n' "$([ $fails -eq 0 ] && echo 'ALL CHECKS PASSED' || echo "$fails CHECK(S) FAILED")"
exit $((fails > 0))
