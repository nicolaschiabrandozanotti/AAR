# Bash output filter: what is known, what is not (1.2)

The hook filter stays **off** (`output_filter.enabled false`): EXPERIMENTAL. Evidence: smoke S1 (`docs/smoke-results.md`) and S5/S5′ (`docs/smoke-1.2.md`, Claude Code 2.1.337). Not a savings claim.

## 1. Successful commands: `PostToolUse` + `updatedToolOutput`

When a Bash command exits 0, Claude Code fires `PostToolUse`; the filter returns `updatedToolOutput` (Bash only). **The replacement works on success**: in S5a the `[AAR output filter: kept 100 of 1668 lines …]` text reached the model [MEASURED, one command]. Two limits showed up in the same run:

- **Pre-truncation at 30k.** The hook received stdout already cut to 29,999 bytes (Bash read-back limit, 30,000 chars). A JSON body cut in the middle cannot be parsed, so the lossy fallback applied and no TOON was produced.
- **Native persisted-output.** Claude Code 2.1.337 saved the original 38,935-byte output to a tool-results file and sent the model a ~2 KB `<persisted-output>` preview (2,253 chars received). For very large outputs the native mechanism already does most of what the hook filter would do, so the filter is largely redundant there.

## 2. Failing commands: UNSUPPORTED by contract

A non-zero exit fires `PostToolUseFailure`, whose output can only add `additionalContext`; it cannot replace the output. The filter is wired to `PostToolUse` only. This is a contract limit, not a bug. Failing test runs and builds, which print the most noise, are outside the hook.

## 3. `aar run`: the supported path, success and failure (opt-in: `aar config set run.enabled true`; see SECURITY.md for the permission-rule caveat)

`aar run -- CMD` wraps the command itself, so no hook is involved and failures are covered. It keeps error/warning lines, the exit code and **stderr always** (footer `stderr: N lines (K shown)`), compacts the rest, and stores the decoded transcript (`aar raw show ID`). Live: S5′b (both sentinels + `exit=3`) and S5′d (TOON row view of 7,638 bytes instead of 38,935). S5b had found stderr being dropped; fixed before S5′.

## 4. Claude Code native truncation (S1)

Independent of AAR, large Bash output is cut before it reaches the model; in S1 the cut dropped the error and stderr lines of a 3,000-line failing probe (the non-error sentinel line survived). The threshold and cut position are not documented. `aar run` keeps errors below the limit.

## 5. stderr

The hook filter rewrites only `stdout`; `stderr`, the exit code and other fields pass through, and any unknown shape returns the original. That protects stderr from the filter, not from native truncation.

## 6. Local transcript versus content sent to the model

- The `type:"user"` entry whose `message.content` holds the `tool_result` is what Claude Code resends to the model (primary evidence).
- That entry's `toolUseResult` keeps the original output as recorded locally; finding the full text there does not mean the model received it.
- `api-request-blob` entries are secondary evidence; their absence proves nothing.

`benchmarks/smoke/check_transcript.py` follows this order.

## Where this leaves the filter

- Successful commands: replacement observed live; benefit limited by the 30k pre-truncation and native persisted-output.
- Failing commands: UNSUPPORTED for the hook; use `aar run`.
- Enabling it is an explicit, experimental choice (`aar config set output_filter.enabled true`); raw copies are 0600 and purged opportunistically (`SECURITY.md`, Retention).
