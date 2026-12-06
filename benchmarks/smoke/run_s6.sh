#!/usr/bin/env bash
# S6 context profile (docs/smoke-1.2.md): TWO `claude -p` invocations (baseline, applied), no retries. Costs real tokens: run it only with authorization.
# usage: run_s6.sh <plugin_dir>   env: SMOKE_DIR (default: new mktemp -d), CLAUDE_BIN (default: claude), CLAUDE_SETTINGS (read-only, default ~/.claude/settings.json)
# The candidate is NOT loaded into claude (the installed AAR stays as is); <plugin_dir> only supplies the CLI for `aar ctx apply/restore`.
# Only <WORK>/.claude/settings.local.json differs between the runs; it is restored at the end (also when step 3 fails).
# Exit: checker's (0 PASS, 1 FAIL, 3 INCONCLUSIVE); 2 setup error (refusal before any invocation).
set -u
PLUGIN="${1:-}"
[ -f "$PLUGIN/runtime/aar.py" ] || { echo "usage: $0 <plugin_dir>" >&2; exit 2; }
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; PLUGIN="$(cd "$PLUGIN" && pwd)"
CLAUDE="${CLAUDE_BIN:-claude}"; command -v "$CLAUDE" >/dev/null || { echo "claude not found" >&2; exit 2; }
BASE="${SMOKE_DIR:-$(mktemp -d)}"; R="$BASE/results-S6"; WORK="$BASE/S6/work"; export AAR_HOME="$BASE/S6/aar_home"
[ -e "$R" ] && { echo "refusing to reuse $R (no reruns)" >&2; exit 2; }
mkdir -p "$WORK" "$AAR_HOME"; WORK="$(cd "$WORK" && pwd)"
[ -e "$WORK/.claude/settings.local.json" ] && { echo "refusing: $WORK/.claude/settings.local.json exists before the baseline" >&2; exit 2; }
python3 "$HERE/make_s6_plan.py" "$WORK" "$BASE/plan.json" --settings "${CLAUDE_SETTINGS:-$HOME/.claude/settings.json}" || exit 2
mkdir -p "$R"; AAR="python3 $PLUGIN/runtime/aar.py"
one() {  # one NAME -> sets TR_NAME; returns 0 if a transcript was found
  local n="$1" sid cost
  ( cd "$WORK" && "$CLAUDE" -p "Reply with the single word OK." --model haiku --effort low --output-format json --tools "" \
      --max-budget-usd 0.50 < /dev/null > "$R/out-$n.json" 2> "$R/err-$n.txt" ); echo "$n claude exit: $?" | tee -a "$R/exit.txt"
  sid="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("session_id",""))' "$R/out-$n.json" 2>/dev/null)"
  cost="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("total_cost_usd",""))' "$R/out-$n.json" 2>/dev/null)"
  echo "$n session_id=$sid cost_usd=$cost" | tee -a "$R/setup.txt"
  [ -n "$sid" ] || return 1
  ls "${CLAUDE_CONFIG_DIR:-$HOME/.claude}"/projects/*/"$sid".jsonl 2>/dev/null | head -1 > "$R/transcript-$n.txt"
  [ -s "$R/transcript-$n.txt" ]
}
echo "== S6 step 1: baseline"
one baseline || { echo "INCONCLUSIVE: baseline invocation/transcript missing (no step 2)"; exit 3; }
echo "== S6 step 2: ctx apply (candidate CLI, AAR_HOME=$AAR_HOME)"
( cd "$WORK" && $AAR ctx apply "$BASE/plan.json" --yes ) || { echo "ctx apply failed; applied run skipped" >&2; ( cd "$WORK" && $AAR ctx restore ); exit 2; }
cp "$WORK/.claude/settings.local.json" "$R/applied-settings.local.json"
echo "== S6 step 3: applied"
one applied; OK=$?
( cd "$WORK" && $AAR ctx restore ) | tee -a "$R/setup.txt"
[ "$OK" = 0 ] || { echo "INCONCLUSIVE: applied invocation/transcript missing"; exit 3; }
python3 "$HERE/check_transcript.py" "$(cat "$R/transcript-applied.txt")" S6 --baseline "$(cat "$R/transcript-baseline.txt")" | tee "$R/verdict.txt"
exit "${PIPESTATUS[0]}"
