# Operational smoke results (1.1.0-rc.2, 2026-12-06)

Claude Code 2.1.337, Sonnet, effort low, `-p`, subscription auth (no API key), candidate loaded with `--plugin-dir` and `enabledPlugins {"aar@aar": false}`, temporary `AAR_HOME` per case. Isolation checked in every transcript: one AAR SessionStart injection, no state written by the active 1.0.1. Evidence: session transcripts checked with `benchmarks/smoke/check_transcript.py`; model answers are not evidence. No reruns.

| Case | Result | Cost (USD, API list equiv.) | Finding |
|---|---|---|---|
| S1 output filter | FAIL | 0.1322 | Exit code 3 makes Claude Code fire `PostToolUseFailure`; the filter runs only on `PostToolUse`, so it never applied. Claude Code itself truncated the failing output to ~10 KB (`[20011 characters truncated]`), which dropped the error line and stderr; the sentinel reached the model. Filter stays disabled. |
| S2 loop guard | FAIL → defect fixed | 0.1142 | `PostToolUseFailure` fired and was recorded, but the model reworded the Bash `description` on each call, so the three calls had three signatures. Fixed (signature ignores `description`); replay of the three real payloads now yields the advisory on the 3rd call only. Not re-run live: default `off`. |
| S3 search coach | INCONCLUSIVE | 0.1039 | The model ran `grep -r TODO . \| wc -l; grep -rc …`; a count-limited grep is excluded by design, so no advisory was correct, but activation was not shown. Default `off`. |
| S4 cache-cold notice | PASS (activation) / estimate overstated | 0.0663 + 0.1328 | One notice, only on the resumed turn after 6 min idle with a 5 min TTL. Announced ~37,897 tokens; observed 26,085 written and 11,962 read (shared prefix still cached). Wording now "up to". |

Total: USD 0.5494 for 5 invocations. Effect on subscription quota is not observable and is not claimed.

## 1.1.1: S2 and S3 re-run with frozen criteria (`docs/smoke-s2-s3.md`)

Same isolation as above, one invocation per case, no reruns, run with `benchmarks/smoke/run_case.sh` and checked by `benchmarks/smoke/check_transcript.py` (PASS/FAIL/INCONCLUSIVE).

| Case | Result | Cost (USD, API list equiv.) | Finding |
|---|---|---|---|
| S2 loop guard | PASS | 0.1464 | Three Bash calls with the identical command and descriptions "attempt one/two/three". `loop.json` held one signature (`694ba3d155623bf5`) with count 3 and notified=1; `events.json` loop_repeats 1, loop_advisories 1. Exactly one `AAR loop guard` notice, after the 3rd call, none before. Session identifier omitted from public documentation. |
| S3 search coach | PASS | 0.0438 | `grep -rn TODO .` was followed by exactly one `AAR search coach` recursive-grep advisory; `grep -rn FIXME .` got none; nothing denied. Session identifier omitted from public documentation. |

Total USD 0.1901 for 2 invocations (API list-price equivalent). Effect on subscription quota is not observable and is not claimed. Both features now default to `advisory`; this shows activation, not savings.
