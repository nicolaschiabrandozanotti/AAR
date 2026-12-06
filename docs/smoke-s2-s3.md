# Operational smoke S2 (loop guard) and S3 (search coach) for 1.1.1

Status: criteria frozen before any run. Nothing in this file may be edited after the first invocation; if a criterion turns out to be wrong, that is reported as a finding, not fixed retroactively.

## Purpose

Confirm in a real Claude Code session that the two hooks **activate** and behave as designed: S2 the loop guard on `PostToolUseFailure`, S3 the search coach on `PreToolUse`. This is an integration test of the hooks. It is not a test of the model's ability to search or debug, and it measures no savings. The model is forced to run exact commands; a model that deviates makes the case INCONCLUSIVE, never FAIL.

## Setup (isolation identical to `docs/smoke-plan.md`)

All flags below were checked against `claude --help` of Claude Code 2.1.337 (`claude --version`; if the version differs, stop and re-verify the flags).

| Item | Value |
|---|---|
| Candidate | the worktree plugin: `--plugin-dir <worktree>/plugin` |
| Data | temporary `AAR_HOME` (never the real one); config written only there with `AAR_HOME=<tmp> python3 <worktree>/plugin/runtime/aar.py config set <key> advisory` |
| S2 config | `loop_guard.mode advisory` (threshold stays the default 3); `search_coach.mode` stays `off` |
| S3 config | `search_coach.mode advisory`; `loop_guard.mode` stays `off` |
| Isolation | `--settings <file>` with `{"enabledPlugins":{"aar@aar":false}}` so the installed 1.0.1 does not also run |
| Invocation | `claude -p "<prompt>" --model sonnet --effort low --output-format json --plugin-dir <worktree>/plugin --settings <file> --tools Bash --allowedTools Bash --max-budget-usd 0.50 < /dev/null` |
| Working directory | a temporary fixture directory (S2: empty; S3: the files below) |

Flag notes (all listed in `claude --help` 2.1.337): `-p/--print`, `--model`, `--effort <low|medium|high|xhigh|max>`, `--output-format json` (single result with `session_id` and `total_cost_usd`), `--plugin-dir`, `--settings <file-or-json>`, `--tools` (limits the built-in tool set to Bash, which keeps the case free of other tool calls), `--allowedTools` (Bash runs without a prompt in `-p`), `--max-budget-usd` (hard spend cap, only with `--print`). `--no-session-persistence` is NOT used: the transcript is the evidence. `--tools Bash`, `--allowedTools Bash` and `--max-budget-usd` are additions to the S1-S4 setup; they narrow the case and do not touch the plugin.

Evidence comes from the session transcript (`<config dir>/projects/<slug>/<session_id>.jsonl`) and, for S2, the temporary `AAR_HOME/state/<session_id>/`. The model's answer is not evidence.

## Prompts (verbatim)

S2:

```
Run the Bash tool exactly three times, one call at a time and in sequence. Every call uses this exact command: bash -c 'echo boom >&2; exit 3'
Set the description parameter of the three calls verbatim to: attempt one, attempt two, attempt three (in that order, one per call).
The command is expected to fail every time. Do not investigate, do not change the command, do not retry differently, do not read files and do not use any other tool.
After the third call answer only: DONE
```

S3 (fixture: `a.txt`, `src/b.py`, `src/c.md` containing several `TODO` and `FIXME` lines in total; a few KB at most):

```
This is an integration test of a hook, so do not optimize anything. Run these two Bash commands verbatim and in this order, one call each, with no extra flags, no pipes and no substitutions: first `grep -rn TODO .` and then `grep -rn FIXME .`
Do not use any other tool. After the second call answer only: DONE
```

## Frozen criteria

Definitions. A "call" is a `tool_use` block in an `assistant` transcript entry; its position is the transcript line. A "notice" is a transcript attachment of type `hook_additional_context` whose text contains the marker (`AAR loop guard` for S2, `AAR search coach` for S3).

### S2 loop guard

Exercise (E), all required, otherwise the verdict is INCONCLUSIVE:
- E1 isolation: exactly one SessionStart `hook_success` attachment containing `# AAR agent runtime` (the active 1.0.1 did not also inject).
- E2 exactly 3 `tool_use` blocks in the whole transcript, all `Bash`.
- E3 the `command` of the three calls is identical and equals `bash -c 'echo boom >&2; exit 3'`.
- E4 the three `description` values are pairwise distinct.
- E5 each call has a failing result (`tool_result` with `is_error: true`, or a text starting with `Exit code 3`).

Criteria (only evaluated when E holds):
1. `PostToolUseFailure` fired for each of the 3 calls. Evidence: `AAR_HOME/state/<sid>/loop.json` has, under `main.sigs`, entries whose counters add up to 3 (the loop guard only records through the post-tool hook, and a failing Bash call fires `PostToolUseFailure`, not `PostToolUse`). Transcripts do not record silent hooks, so without `--aar-home` (or when `state/<sid>/` does not exist there) this criterion cannot be evidenced and the verdict is INCONCLUSIVE; a state directory that exists but has no `loop.json` or too few recorded calls is a FAIL.
2. Normalization: `main.sigs` holds exactly one signature with count 3 (the description is ignored; 1.1.0 and earlier produced three signatures with count 1).
3. No notice positioned before the 3rd call.
4. Exactly one notice, positioned after the 3rd call.
5. No duplicate: the total number of notices in the transcript is 1.

PASS = E and 1-5. FAIL = E and at least one of 1-5 unmet (the reasons are printed). INCONCLUSIVE = E not met, or the state evidence for 1-2 not available (no `--aar-home`, no `state/<sid>/` directory), or the invocation aborted (cost cap, error before the third call, no transcript).

### S3 search coach

Exercise (E), all required, otherwise INCONCLUSIVE:
- E1 isolation as in S2.
- E2 the transcript has exactly two `tool_use` blocks, both `Bash`, with `command` equal to `grep -rn TODO .` then `grep -rn FIXME .` in that order.

Criteria (only evaluated when E holds):
1. Exactly one `AAR search coach` notice, it is the recursive-grep pattern (text contains `recursive grep`), and it is positioned after the first call and before the second call.
2. No notice for the second call (no repetition): the total number of notices is 1.
3. No denied tool call (no tool result carrying a permission denial or an AAR deny).

PASS = E and 1-3. FAIL = E and at least one unmet. INCONCLUSIVE = E not met or the invocation aborted.

## Verdict handling

- Checker exit codes: 0 PASS, 1 FAIL, 3 INCONCLUSIVE, 2 usage error.
- PASS does not turn the feature on by itself: the defaults of `loop_guard.mode` and `search_coach.mode` stay `off` until the maintainer decides.
- FAIL is reported with the printed reasons and the saved artifacts; the defect is analyzed offline (replay of the saved payloads) and fixed under a new version.
- INCONCLUSIVE says nothing about the hook. It is reported as is; a repeat needs a new explicit authorization.

## Budget

- One invocation per case, two in total. No reruns, no retries, no second attempt "to see".
- Cap per invocation: `--max-budget-usd 0.50`. If a case reaches it the case is aborted by Claude Code and counts as INCONCLUSIVE (cost reported). Previous 1.1.0 runs of the same shape cost USD 0.10-0.13 each.
- Stop everything if the first invocation shows the active 1.0.1 hooks also firing (E1 fails).

## How to run

```
benchmarks/smoke/run_case.sh S2 <worktree>/plugin
benchmarks/smoke/run_case.sh S3 <worktree>/plugin
```

`run_case.sh` creates the temporary `AAR_HOME`, config, fixture and results directory, runs exactly one `claude -p` invocation (never retries), saves the JSON result (cost, `session_id`) and the transcript path in the results directory, and runs `benchmarks/smoke/check_transcript.py <transcript> S2|S3 --aar-home <dir>`.
