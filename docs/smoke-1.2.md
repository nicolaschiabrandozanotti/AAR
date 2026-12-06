# 1.2 operational smokes — frozen criteria (written before any run)

Budget: ≤ 6 model invocations and ≤ USD 3 (API list-price equivalent) in total, subscription auth, no reruns.
Candidate loaded with `--plugin-dir <build>/plugin`, installed AAR disabled for the run via `--settings` (`enabledPlugins {"aar@aar": false}`),
temporary `AAR_HOME`. Evidence = session transcript (`type:"user"` tool_result content, as in `docs/output-filter.md` §5) and AAR state files; model answers are not evidence.
Stop rule: missing transcript/usage data, a material defect, or budget exhausted → stop, record, no rerun.

| Case | Invocations | Contract under test | PASS iff | FAIL iff |
|---|---|---|---|---|
| S5a hook filter, successful command | 1 (shared with S5b/S5c) | `PostToolUse.updatedToolOutput` replaces Bash stdout live | the tool_result content for `python3 gen.py ok` (exit 0, ~40 KB uniform JSON) is the filtered form (TOON or minified marker) and is smaller than the original stdout | tool_result equals the original stdout |
| S5b wrapper, failing command | same | `aar run` keeps error + stderr of a failing command and the exit code | tool_result for `aar run -- python3 gen.py fail` (3000 noise lines, `ERROR-SENTINEL-7` mid-stream on stdout, `STDERR-SENTINEL-9` on stderr, exit 3) contains both sentinels and `exit=3`, and is < 30,000 chars | either sentinel or the exit code is missing |
| S5c plugin `bin/` on PATH | same | `aar` resolves as a bare command from the plugin dir | `aar q count SENTINEL-7` runs (no "command not found") | command not found |
| S6 context profile | 2 (baseline, applied) | project-local `.claude/settings.local.json` written by `aar ctx apply` reduces the startup prefix | first-request input tokens (input + cache read + cache write) of the applied run are lower than the baseline run, same model, same prompt, same dir | not lower, or a protected component disappeared |
| S7 retrieval adoption (naturalistic) | 1 | coach advisory naming `aar q` changes the next search | after a coach advisory, a later search in the same session uses `aar q` | an advisory fired and no `aar q` call followed → FAIL; no advisory → INCONCLUSIVE |

Activation is not savings: S6 is the only case that measures a token difference, on one prompt, one model.

## Amendment (frozen after S5, before any further run)

S5 found a material defect in `aar run` (stderr line dropped). Per the stop rule the series stopped; after the fix one
**declared confirmation case** S5′ is allowed (counts against the same 6-invocation budget). S5's verdict stays FAIL.

| Case | Invocations | Contract under test | PASS iff | FAIL iff |
|---|---|---|---|---|
| S5′b wrapper, failing command (post-fix) | 1 (shared) | as S5b | same as S5b | same as S5b |
| S5′d serialization sent to the model | same | `aar run -- python3 gen.py ok` (~39 KB uniform JSON) delivers a TOON body | tool_result contains a TOON tabular header `[240]{` and the `aar run` footer, and is < 30,000 chars | tool_result is raw/pretty JSON or Claude Code's persisted-output preview |

## Results

Claude Code 2.1.337, subscription auth. 5 invocations, total USD 0.2813 (API list-price equivalent). No reruns beyond the declared S5′. Costs are API list-price equivalents, not quota.

| Case | Session | USD | Verdict |
|---|---|---|---|
| S5 (a, b, c) | S5-session | 0.1553 | **FAIL** (S5a observed, S5b defect, S5c PASS) |
| S6 baseline / applied | S6-baseline / S6-applied | 0.0064 / 0.0016 | **PASS** |
| S7 | 76d6dfe7… | 0.0537 | **INCONCLUSIVE** |
| S5′ (b, d) | S5-confirmation | 0.0643 | **PASS** |

**S5 — FAIL.**
- S5a: the hook's `updatedToolOutput` replacement WAS observed live for the first time: the `[AAR output filter: kept 100 of 1668 lines …]` text reached the model. But the hook received stdout already cut to 29,999 bytes (Bash read-back limit, 30,000 chars), so the JSON could not be parsed: lossy fallback, no TOON. Claude Code 2.1.337 also saved the original 38,935-byte output to a tool-results file and sent the model a ~2 KB `<persisted-output>` preview (2,253 chars received).
- S5b: FAIL. `aar run` kept the error sentinel and `exit=3` but dropped the mid-stream stderr line (material defect). Fixed: stderr is kept within the budget; overflow counted in the footer; footer `stderr: N lines (K shown)`.
- S5c: PASS. `aar` resolved as a bare command from the plugin `bin/`.

**S6 — PASS.** Haiku, effort low, `--tools ""`, prompt "Reply with the single word OK.". First-request prompt tokens (input + cache write + cache read): 32,190 → 7,853 (−24,337) [MEASURED, one prompt, one model]. Applied plan: `disableClaudeAiConnectors` + `enabledPlugins` false for pr-review-toolkit, modern-web-guidance, antislop, code-simplifier. Protected components (Ponytail, Superpowers, AAR) present in both runs. Restore removed the file (it did not exist before). Caveat: with `--tools ""` there are no built-in tool schemas, so the absolute numbers are not those of a normal session; most of the delta is claude.ai connector content. Quota effect not observable.

**S7 — INCONCLUSIVE.** The model ran `grep -rnw "compute_total" . | head -50` (2,078 chars, 41 lines), already bounded, so no coach advisory fired by design. No evidence of `aar q` adoption without a stimulus.

**S5′ — PASS.**
- S5′b: both sentinels and `exit=3` delivered.
- S5′d: `aar run -- python3 gen.py ok` delivered a TOON row view (`[240]{…}` header, rows K of 240, explicit omitted-row marker, raw id) of 7,638 bytes instead of 38,935 [MEASURED locally; same command live].

Activation is not savings: only S6 measures a token difference (one prompt, one model).
