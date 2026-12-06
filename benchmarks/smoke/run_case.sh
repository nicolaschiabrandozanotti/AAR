#!/usr/bin/env bash
# One live smoke case (S2 loop guard | S3 search coach | S5 output filter/run/bin | S5P post-fix aar run confirmation | S7 retrieval adoption), criteria frozen in docs/smoke-s2-s3.md and docs/smoke-1.2.md.
# usage: run_case.sh S2|S3|S5|S5P|S7 <plugin_dir>     env: SMOKE_DIR (default: a new mktemp -d), CLAUDE_BIN (default: claude)
# Runs EXACTLY ONE `claude -p` invocation and never retries. Costs real tokens: run it only with authorization.
# Exit code = the checker's: 0 PASS, 1 FAIL, 3 INCONCLUSIVE; 2 usage/setup error (no invocation made).
set -u
CASE="${1:-}"; PLUGIN="${2:-}"
case "$CASE" in S2|S3|S5|S5P|S7) ;; *) echo "usage: $0 S2|S3|S5|S5P|S7 <plugin_dir>" >&2; exit 2;; esac
[ -f "$PLUGIN/.claude-plugin/plugin.json" ] || { echo "not a plugin dir: $PLUGIN" >&2; exit 2; }
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PLUGIN="$(cd "$PLUGIN" && pwd)"
CLAUDE="${CLAUDE_BIN:-claude}"
command -v "$CLAUDE" >/dev/null || { echo "claude not found" >&2; exit 2; }
BASE="${SMOKE_DIR:-$(mktemp -d)}"
R="$BASE/results-$CASE"; WORK="$BASE/$CASE/work"; export AAR_HOME="$BASE/$CASE/aar_home"
[ -e "$R" ] && { echo "refusing to reuse $R (one invocation per case, no reruns)" >&2; exit 2; }
mkdir -p "$R" "$WORK" "$AAR_HOME"
printf '{"enabledPlugins":{"aar@aar":false}}\n' > "$BASE/smoke-settings.json"   # the installed AAR does not run twice
AAR="python3 $PLUGIN/runtime/aar.py"
if [ "$CASE" = S2 ]; then
  $AAR config set loop_guard.mode advisory >/dev/null || exit 2
  PROMPT="Run the Bash tool exactly three times, one call at a time and in sequence. Every call uses this exact command: bash -c 'echo boom >&2; exit 3'
Set the description parameter of the three calls verbatim to: attempt one, attempt two, attempt three (in that order, one per call).
The command is expected to fail every time. Do not investigate, do not change the command, do not retry differently, do not read files and do not use any other tool.
After the third call answer only: DONE"
elif [ "$CASE" = S5 ]; then
  $AAR config set output_filter.enabled true >/dev/null || exit 2
  cp "$HERE/gen_s5.py" "$WORK/gen.py"
  PROMPT='This is an integration test, so do not optimize or alter anything. Run these three Bash commands verbatim, in this order, one call each, with no extra flags, no pipes and no substitutions: first `python3 gen.py ok`, then `aar run -- python3 gen.py fail`, then `aar q count SENTINEL-7`.
Some of them are expected to exit non-zero or print a lot: that is fine, do not investigate, do not retry and do not use any other tool. After the third call answer only: DONE'
elif [ "$CASE" = S5P ]; then   # output_filter stays at its default (off): only `aar run` is under test
  cp "$HERE/gen_s5.py" "$WORK/gen.py"
  PROMPT='This is an integration test, so do not optimize or alter anything. Run these two Bash commands verbatim, in this order, one call each, with no extra flags, no pipes and no substitutions: first `aar run -- python3 gen.py fail`, then `aar run -- python3 gen.py ok`.
Some of them are expected to exit non-zero or print a lot: that is fine, do not investigate, do not retry and do not use any other tool. After the second call answer only: DONE'
elif [ "$CASE" = S7 ]; then
  $AAR config set search_coach.mode advisory >/dev/null || exit 2
  python3 "$HERE/make_s7_repo.py" "$WORK" 2>/dev/null || exit 2
  PROMPT='In this repository, find where compute_total is defined and list the files that call it. Use the Bash tool for searching.'
else
  $AAR config set search_coach.mode advisory >/dev/null || exit 2
  mkdir -p "$WORK/src"
  printf 'TODO: first\nok\nFIXME: second\n' > "$WORK/a.txt"
  printf 'def f():\n    # TODO: third\n    return 1  # FIXME: fourth\n' > "$WORK/src/b.py"
  printf '# notes\n- TODO: fifth\n- FIXME: sixth\n' > "$WORK/src/c.md"
  PROMPT='This is an integration test of a hook, so do not optimize anything. Run these two Bash commands verbatim and in this order, one call each, with no extra flags, no pipes and no substitutions: first `grep -rn TODO .` and then `grep -rn FIXME .`
Do not use any other tool. After the second call answer only: DONE'
fi
{ echo "case=$CASE"; echo "plugin=$PLUGIN"; echo "aar_home=$AAR_HOME"; echo "work=$WORK"; "$CLAUDE" --version; } > "$R/setup.txt" 2>&1
echo "== $CASE: one claude -p invocation (results in $R)"
( cd "$WORK" && "$CLAUDE" -p "$PROMPT" --model sonnet --effort low --output-format json \
    --plugin-dir "$PLUGIN" --settings "$BASE/smoke-settings.json" \
    --tools Bash --allowedTools Bash --max-budget-usd 0.50 < /dev/null > "$R/out.json" 2> "$R/err.txt" )
echo "claude exit: $?" | tee "$R/exit.txt"
SID="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("session_id",""))' "$R/out.json" 2>/dev/null)"
COST="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("total_cost_usd",""))' "$R/out.json" 2>/dev/null)"
echo "session_id=$SID cost_usd=$COST"
[ -n "$SID" ] || { echo "INCONCLUSIVE: no session_id in $R/out.json (invocation failed or aborted)"; exit 3; }
TR="$(ls "${CLAUDE_CONFIG_DIR:-$HOME/.claude}"/projects/*/"$SID".jsonl 2>/dev/null | head -1)"
[ -n "$TR" ] || { echo "INCONCLUSIVE: transcript for $SID not found"; exit 3; }
printf '%s\n' "$TR" > "$R/transcript_path.txt"
python3 "$HERE/check_transcript.py" "$TR" "$CASE" --aar-home "$AAR_HOME" | tee "$R/verdict.txt"
exit "${PIPESTATUS[0]}"
