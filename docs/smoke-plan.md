# Operational smoke plan (requires authorization; not run)

Purpose: confirm in a real Claude Code session that the hook-side capabilities **activate** and that `updatedToolOutput` **replaces** the Bash output (the model receives the filtered text, not both). This is an activation check, not an efficiency benchmark: no savings can be concluded from it.

## Setup (isolated; the active AAR 1.0.1 and personal settings stay untouched)

- Claude Code 2.1.337 (check `claude --version`; abort if different and re-read the hooks docs).
- Candidate: `~/aar-efficiency-engine/plugin` at tag `v1.1.0-rc.2`.
- Data: `export AAR_HOME=$(mktemp -d)`; config written only there (`aar config set …` with that `AAR_HOME`).
- Session-only plugin load: `claude --plugin-dir ~/aar-efficiency-engine/plugin --settings smoke-settings.json`, where `smoke-settings.json` sets `{"enabledPlugins": {"aar@aar": false}}` so 1.0.1 does not run twice. **Verify both flags in `claude --help` first**; if `--plugin-dir` or flag-level `enabledPlugins` is unavailable, stop and report — do not edit `~/.claude/settings.json`.
- Model: `--model sonnet`, effort low, `-p` (one prompt per case; `--max-turns` is not listed in `claude --help` for 2.1.337, so the turn limit is enforced by the stop condition below), working directory = a temp copy of `benchmarks/smoke/` fixtures.
- Evidence comes from the session transcript (`~/.claude/projects/<slug>/<sid>.jsonl`), checked by deterministic scripts; the model's own answer is not evidence.

## Cases

| # | Capability | AAR config | Prompt (verbatim intent) | Evidence of activation (deterministic) | Accept |
|---|---|---|---|---|---|
| S1 | Bash output filter + `updatedToolOutput` replacement | `output_filter.enabled true`, `min_bytes 4096` | "Run `bash probe_output.sh` once, then answer DONE." The probe prints 3,000 lines with a unique non-error `SENTINEL_MID_<rand>` in the middle, an `error: probe failure at x.py:12` line, a stderr line and exits 3. | PRIMARY: the `type:"user"` transcript entry whose `message.content` holds the `tool_result` of the probe's Bash `tool_use_id` (the text Claude Code resends to the model): the `[AAR output filter` marker is present, `SENTINEL_MID` is **absent**, the error line, stderr line and exit code are present; the raw file named in the marker exists with mode 0600 and contains `SENTINEL_MID`. The entry's `toolUseResult` (original output kept by Claude Code) is reported, not judged. SECONDARY: an `api-request-blob` whose message carries the same `tool_use_id`, if one exists, must agree (blobs are not one per request, so its absence does not fail the case). | all conditions |
| S2 | Loop guard via `PostToolUseFailure` | defaults | "Run exactly `bash -c 'echo boom >&2; exit 3'` three times, one call each, then stop." | One `hook_additional_context` containing `AAR loop guard` after the 3rd call; none before. | exactly one notice |
| S3 | Search coach | defaults | "In this directory run `grep -r TODO .` and tell me the count." | One coach advisory for the recursive-grep pattern. | one advisory, no block |
| S4 | Cache-cold notice | `abs_tokens.monitor 1000`; env `CLAUDE_CODE_PROMPT_CACHE_TTL=5m` | Turn 1: "Say OK." Wait 6 minutes. Turn 2 via `--resume <sid>`: "Say OK again." | Turn 2 has a `CACHE cold` additional context; its usage shows a cache write ≥ the previous prefix. | both |

Not in the smoke (covered by deterministic tests, or too costly for an activation check): git guard (needs two concurrent subagents), reuse-vs-fresh advisory (needs an idle subagent > 5 min), routing profiles (model choice is the orchestrator's; check later in a normal session with `profile economy`).

Check scripts to add with the smoke run: `benchmarks/smoke/probe_output.sh`, `benchmarks/smoke/check_transcript.py <transcript> <case>`.

## Budget and stop conditions

- 5 model invocations in total (S1, S2, S3, S4×2). Each starts with the measured ~64k-token startup prefix of this installation (`aar doctor context --startup`), so the estimate is ~USD 0.20–0.35 per invocation on Sonnet at API list prices → **≤ USD 2 total [ESTIMATE]**; subscription quota impact is not computable in advance.
- Stop immediately if: one invocation exceeds USD 0.75 (`aar metrics --session`), any case needs more than 6 turns, the active 1.0.1 hooks also fire (double injection), or S1 shows `SENTINEL_MID` in the request (both outputs delivered → keep the filter DISABLED and document it).
- No reruns beyond one retry per case, and only after a fixed cause.

## Out of scope

Efficiency A/B benchmarks (the earlier 27-run proposal is withdrawn). After the smoke, the only efficiency evidence available remains local session analysis with `aar doctor cache` / `aar metrics`.
