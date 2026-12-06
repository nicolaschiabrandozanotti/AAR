#!/usr/bin/env bash
# Install, upgrade or roll back AAR from a versioned release artifact (no git, no network).
#   install-from-artifact.sh --tarball adaptive-agent-runtime-<V>.tar.gz [--sums SHA256SUMS] [--apply]
#   install-from-artifact.sh --switch <V> [--apply]            (upgrade/rollback to a release already extracted)
# Options: --releases-dir DIR (env AAR_RELEASES_DIR, default ~/.local/share/aar/releases)  --scope user|project|local (default user)
# Without --apply it only prints what it would do. Honors CLAUDE_CONFIG_DIR (the claude CLI does).
# A release dir <releases>/<V> is immutable: extracting over an existing one is refused. Switching versions =
# point the `aar` marketplace at another release dir and reinstall, keeping the plugin data directory (--keep-data).
set -euo pipefail
TARBALL=""; SUMS=""; SWITCH=""; APPLY=0; SCOPE=user
REL="${AAR_RELEASES_DIR:-$HOME/.local/share/aar/releases}"
die() { echo "error: $*" >&2; exit 1; }
while [ $# -gt 0 ]; do
  case "$1" in
    --tarball) TARBALL="${2:?}"; shift 2;; --sums) SUMS="${2:?}"; shift 2;; --switch) SWITCH="${2:?}"; shift 2;;
    --releases-dir) REL="${2:?}"; shift 2;; --scope) SCOPE="${2:?}"; shift 2;; --apply) APPLY=1; shift;;
    -h|--help) sed -n '2,9p' "$0" | sed 's/^# \{0,1\}//'; exit 0;;
    *) die "unknown argument: $1";;
  esac
done
[ -n "$TARBALL" ] && [ -n "$SWITCH" ] && die "use --tarball or --switch, not both"
[ -n "$TARBALL" ] || [ -n "$SWITCH" ] || die "need --tarball FILE or --switch VERSION (see --help)"
command -v claude >/dev/null || die "claude CLI not found"
case "$SCOPE" in user|project|local) ;; *) die "invalid --scope";; esac
CFG="${CLAUDE_CONFIG_DIR:-$HOME/.claude}"

if [ -n "$TARBALL" ]; then
  [ -f "$TARBALL" ] || die "no such file: $TARBALL"
  B="$(basename "$TARBALL")"
  case "$B" in adaptive-agent-runtime-*.tar.gz) ;; *) die "unexpected artifact name: $B";; esac
  V="${B#adaptive-agent-runtime-}"; V="${V%.tar.gz}"
  [[ "$V" =~ ^[0-9][0-9A-Za-z.+-]*$ ]] || die "invalid version in artifact name: $V"
  SUMS="${SUMS:-$(dirname "$TARBALL")/SHA256SUMS}"
  [ -f "$SUMS" ] || die "checksum file not found: $SUMS"
  WANT="$(awk -v f="$B" '{n=$2; sub(/^\*/,"",n); if (n==f) print $1}' "$SUMS" | head -1)"
  [ -n "$WANT" ] || die "$B is not listed in $SUMS"
  GOT="$(sha256sum "$TARBALL" | awk '{print $1}')"
  [ "$WANT" = "$GOT" ] || die "SHA256 mismatch for $B (expected $WANT, got $GOT); nothing was extracted"
  DEST="$REL/$V"
  [ ! -e "$DEST" ] || die "release $V already exists at $DEST (releases are immutable); use --switch $V to select it"
else
  V="$SWITCH"; [[ "$V" =~ ^[0-9][0-9A-Za-z.+-]*$ ]] || die "invalid version: $V"
  DEST="$REL/$V"
  [ -f "$DEST/.claude-plugin/marketplace.json" ] || die "release $V is not extracted at $DEST"
fi

echo "AAR $V  (config dir: $CFG, scope: $SCOPE)"
[ -n "$TARBALL" ] && echo "  1. checksum OK ($B); extract into $DEST (new, immutable)"
[ -z "$TARBALL" ] && echo "  1. use the existing release $DEST"
echo "  2. claude plugin uninstall aar@aar -s $SCOPE --keep-data   (only if installed; the data directory is kept)"
echo "  3. claude plugin marketplace remove aar                     (only if present)"
echo "  4. claude plugin marketplace add --scope $SCOPE $DEST"
echo "  5. claude plugin install aar@aar -s $SCOPE"
[ "$APPLY" = 1 ] || { echo "dry run: nothing changed. Add --apply to do it."; exit 0; }

if [ -n "$TARBALL" ]; then
  mkdir -p "$REL"
  TMP="$(mktemp -d "$REL/.extract-$V.XXXXXX")"; trap 'rm -rf "$TMP"' EXIT
  tar -xzf "$TARBALL" -C "$TMP" --strip-components=1
  GV="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["version"])' "$TMP/plugin/.claude-plugin/plugin.json")" || die "artifact has no plugin/.claude-plugin/plugin.json"
  [ "$GV" = "$V" ] || die "artifact name says $V but plugin.json says $GV; nothing installed"
  [ -f "$TMP/.claude-plugin/marketplace.json" ] || die "artifact has no .claude-plugin/marketplace.json"
  [ ! -e "$DEST" ] || die "release $V appeared meanwhile at $DEST"
  mv "$TMP" "$DEST"; trap - EXIT
  echo "extracted $DEST"
fi
# capture first, then grep: `cmd | grep -q` under pipefail can die of SIGPIPE (141) and silently skip the step
PREV="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["plugins"]["aar@aar"][0]["version"])' "$CFG/plugins/installed_plugins.json" 2>/dev/null || true)"
PLIST="$(claude plugin list 2>/dev/null || true)"
MLIST="$(claude plugin marketplace list 2>/dev/null || true)"
# after the uninstall the plugin is gone until the install succeeds: say so, with the way back
fail_after_uninstall() {
  echo "error: $1 failed; aar@aar is now UNINSTALLED (data directory kept)." >&2
  if [ -n "$PREV" ] && [ "$PREV" != "$V" ] && [ -d "$REL/$PREV" ]; then
    echo "  reinstall the previous release: $0 --switch $PREV --releases-dir $REL --scope $SCOPE --apply" >&2
  else
    echo "  reinstall a release you still have: $0 --switch <version> --releases-dir $REL --scope $SCOPE --apply" >&2
  fi
  exit 1
}
case "$PLIST" in *aar@aar*) claude plugin uninstall aar@aar -s "$SCOPE" --keep-data || { echo "error: uninstall failed; nothing else was changed" >&2; exit 1; };; esac
if printf '%s\n' "$MLIST" | grep -qE "(^|[^A-Za-z0-9_-])aar([^A-Za-z0-9_-]|$)"; then claude plugin marketplace remove aar || fail_after_uninstall "marketplace remove"; fi
claude plugin marketplace add --scope "$SCOPE" "$DEST" || fail_after_uninstall "marketplace add"
claude plugin install aar@aar -s "$SCOPE" || fail_after_uninstall "install"
echo "installed AAR $V from $DEST. Restart Claude Code or start a new session."
