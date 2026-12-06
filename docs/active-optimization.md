# AAR 1.2 — Active Optimization (design contract)

This is the canonical 1.2 document: status per capability, comparison with v1.1.1, interactions and overhead. Smoke evidence: `docs/smoke-1.2.md`.

Canonical design for 1.2.0. Status vocabulary: ACTIVE, OPTIONAL, EXPERIMENTAL, UNSUPPORTED, DEFERRED, REJECTED.
Constraints for every component: Python stdlib only; no network; no model calls; no command rewriting; no global
settings changes; failures fall back to the original (raw) behavior; nothing secret in metrics.

## Verified native contracts (code.claude.com docs, checked 2026-12-06)

| Contract | Fact | Consequence |
|---|---|---|
| `PostToolUse.updatedToolOutput` | Replaces tool output; Bash shape `{stdout, stderr, interrupted, isImage}`; MCP: `updatedMCPToolOutput` | Hook filter usable for successful commands only |
| `PostToolUseFailure` | Input `error` (string, `Exit code N` first line), `is_interrupt`, `duration_ms`; output can only add `additionalContext` | Failing output cannot be replaced by a hook → explicit wrapper `aar run` |
| Bash read-back limit | `BASH_MAX_OUTPUT_LENGTH` / `bashOutputMaxChars`, default 30,000 chars | Native truncation may drop error lines (S1); the wrapper keeps them below the limit |
| Plugin `bin/` | On the Bash tool `PATH` while the plugin is enabled | `aar` is a bare command for the model |
| Project-local settings | `enabledPlugins`, `skillOverrides` (not plugin skills), `disableClaudeAiConnectors`, `env.ENABLE_TOOL_SEARCH`, `promptCacheTtl`, `subagentPromptCacheTtl`, `model`, `effortLevel`, `autoMemoryEnabled` are valid in `.claude/settings.local.json` | Profiles are applied per project, reversibly |

## Components

1. **Adaptive serialization** (`runtime/serialize.py`, `aar fmt`): raw | minified JSON | TOON (subset promoted from
   `benchmarks/serialization_bench.py`). TOON only for uniform arrays of flat records with ≥ `serialization.toon_min_rows`
   (6) rows and an estimated saving ≥ 10% after counting a one-line format note; every TOON output is decoded and
   compared (types, nulls, unicode, float text) before use, else minified JSON; non-JSON → raw.
2. **Tool output wrapper** (`runtime/runwrap.py`, `aar run [--budget B] -- CMD…`, `aar raw show ID [--lines a-b|--grep P]`):
   runs the command, keeps stdout/stderr arrival order, returns the command's exit code. Output ≤ budget → verbatim.
   Larger → error/warning/failure/`path:line`/summary lines kept within the budget (stderr up to half the body budget; overflow counted in the footer with the recovery command), head/tail, repeated lines collapsed, JSON via
   `serialize`; footer states exit code, sizes, omitted line counts and the raw id. Raw copy 0600 under `AAR_HOME/raw`
   (same cap/retention as the output filter). Works for failing commands because no hook is involved.
3. **Smart retrieval** (`runtime/retrieval.py`, `aar q MODE …`): modes `exists`, `count`, `files`, `grep`, `def`,
   `refs`, `outline`, `range`, `map`. Backends: auto = git grep → Python walk (rg only via `--backend rg`, EXPERIMENTAL; ast-grep/ctags used when present for `def`).
   Budgeted output grouped by file, `--page N`, explicit "omitted: X matches in Y files", `complete: yes|no` with reason
   and the exact full-search fallback command. Backend errors are shown, never hidden.
4. **Context / cache / model profiles** (`runtime/profiles.py`, `aar ctx inventory|plan|apply|validate|restore`,
   `aar profile apply NAME`, `aar launch NAME`): plan = JSON of proposed project-local settings with evidence; apply
   needs `--yes` (default is dry run), backs up the original file, writes a manifest with hashes; validate re-reads the
   effective settings and counts loaded items; restore puts the backup back byte-identical. Protected (never proposed
   without `--allow NAME`): security plugins, the AAR plugin itself, anything the plan cannot attribute.
5. **Operational learning** (EXPERIMENTAL, off by default; `runtime/learn.py`, `aar learn show|on|off|forget`): per-project store of observed facts
   from hooks: validation commands that succeeded, failing command heads (`exit N|<command head>`), and loop,
   duplicate-read and coach pattern names. Minimum evidence, expiry, cap; facts only from structured fields (tool name,
   command head, exit code), never from tool output text; secrets scrubbed. Influence: ≤ 2 short lines at SessionStart
   (opt-in, only when enabled); nothing else changes.
6. **Efficiency feedback** (`aar metrics --efficiency`): per mechanism eligible / applied / fallback / recovered /
   bytes in-out / errors; recommends disabling a mechanism whose recoveries exceed 30% of applications (≥ 5 samples).
7. **Search coach** advisories point to the concrete `aar q` command (and `aar run` only when `run.enabled` is true) for the triggering pattern.
8. **Context lifecycle**: `aar handoff` prepares a checkpoint + the one-line resume text for a user-run `/clear`.

## Capability status (1.2.0)

Evidence labels: [MEASURED] observed; [ESTIMATE] reasoning only. S5/S5′/S6/S7: `docs/smoke-1.2.md`. "Consumption" = what the mechanism can reduce; no percentage is claimed beyond the measured figures stated.

| Capability | What it does | Consumption it can reduce | Activates | Evidence | Disable | On failure | Status |
|---|---|---|---|---|---|---|---|
| `aar run` (opt-in: `run.enabled`) | Runs a command, keeps errors, stderr, exit code; compacts large output; raw copy | Tool-result tokens of noisy commands, success or failure | Only when the model/user calls it | S5′b both sentinels + `exit=3`; S5′d 7,638 vs 38,935 bytes [MEASURED] | Do not call it | Raw copy not storable → verbatim replay | **ACTIVE** (explicit use; live S5′) |
| Adaptive serialization (`aar run`, `aar fmt`) | TOON only for uniform tables ≥ 6 rows; over budget: row view (lossy VIEW, raw recovery via `aar raw show`) | Tokens of large uniform JSON | Uniform array ≥ `serialization.toon_min_rows`, proven lossless or row view over budget | S5′d [MEASURED locally; same command live] | `serialization.toon false` | Not provably lossless → minified JSON or raw | **ACTIVE** |
| Hook output filter | `PostToolUse` `updatedToolOutput` rewrite of Bash stdout | Large successful outputs | `output_filter.enabled true` | S5a: replacement seen live; input pre-cut at 29,999 bytes → lossy fallback; native persisted-output overlaps | Default off | Unknown shape → original output | **EXPERIMENTAL** (off) |
| `PostToolUseFailure` replacement | — | — | — | Contract: only `additionalContext` | — | — | **UNSUPPORTED** |
| `aar q` | Budgeted search with explicit omissions (`exists`…`map`) | Search/read result tokens | On demand | S7 INCONCLUSIVE: adoption unproven; rg backend checked against real ripgrep 14.1.1 on one fixture (optional test, `AAR_RG_BIN`), not in the default suite | Do not call it | Backend error shown; fallback command given | **ACTIVE** on demand; rg backend **EXPERIMENTAL** |
| Coach advisories (concrete commands) | One advisory per pattern naming the `aar q`/`aar run` command | Repeated unbounded searches/reads | Pattern seen (`search_coach.mode advisory`) | S3 (1.1.1); S7: no advisory on an already bounded grep (by design) | `search_coach.mode off` | Advisory only; never blocks | **ACTIVE** (advisory) |
| Context profiles (`aar ctx`) | Project-local `enabledPlugins`/connectors plan, apply with `--yes`, restore | Startup prefix | User runs `aar ctx apply` | S6: first-request prompt tokens 32,190 → 7,853 (−24,337) [MEASURED, one prompt, one model; `--tools ""`, mostly claude.ai connector content] | `aar ctx restore` | Backup restored byte-identical; protected components never proposed | **OPTIONAL** |
| Profile apply / launch (model, effort, cache TTL) | Writes `model`/`effortLevel`/`subagentPromptCacheTtl` project-locally | Model price/effort | User runs `aar profile apply` / `aar launch` | Keys taken from docs; offline tests; no live smoke | `aar ctx restore` | Dry run by default | **EXPERIMENTAL** |
| Operational learning | Per-project observed facts, ≤ 2 lines at SessionStart | Repeated failed attempts [ESTIMATE] | `learn.enabled true` (default **false**) | None live | `aar learn off` / default | Store errors ignored | **EXPERIMENTAL** opt-in |
| Efficiency feedback | `aar metrics --efficiency` counters | Diagnosis only | Always counts | `eff.json` counters observed live in S5 | — | Counters missing → empty report | **ACTIVE** |
| Handoff (`aar handoff`) | Checkpoint + resume line for a user-run `/clear` | Context carried across sessions | On demand | Offline tests | Do not call it | Never runs `/clear` | **ACTIVE** on demand |
| Cache-cold notice / reuse advisory | Unchanged from 1.1.1 | Re-writes after idle gaps | Prompt after an idle gap | 1.1.1 | `cache.cold_notice false` | Advisory only | **ACTIVE** (unchanged) |
| ast-grep / ctags for `def` | Structural definition lookup | — | — | — | — | — | **DEFERRED** |
| Persistent indexes, RepoMap, Serena | — | — | — | `aar q outline/map` cover the no-index case | — | — | **DEFERRED** / **REJECTED** |
| RTK, headroom, context-mode, LLMLingua, learned micro-skills | — | — | — | Reasons in `docs/efficiency-engine.md` (unchanged) | — | — | **REJECTED** |

Limitations and residuals:
- Plugin `bin/` triggers the claude.ai publication warning (`claude plugin validate --strict`); Claude Code loads it.
- Claude Code's kill behavior for timed-out Bash calls is not verified live. Local process-group signal tests passed with the documented POSIX SIGINT/background-process exception; signaling only the wrapper PID can leave descendants alive.
- TOON is a declared subset: 240 official fixtures passed, 324 outside scope. See `docs/serialization.md`; full-format conformance is not claimed.
- Adoption of `aar q` is unproven (S7 inconclusive).
- Profile / launch model, effort and TTL settings were not smoke-tested.
- `--backend rg` is EXPERIMENTAL; it does not search dotfiles or dot dirs (no `--hidden`, deliberate) while git grep / py do (checked on one fixture against real ripgrep 14.1.1 and in an optional test run with `AAR_RG_BIN`; the default suite uses a fake rg; one rg version).

## v1.1.1 vs 1.2

| Aspect | v1.1.1 | 1.2.0 |
|---|---|---|
| Large/failing Bash output | Hook filter off; failure path out of reach; native truncation may drop errors | `aar run` (opt-in, `run.enabled`) keeps errors/stderr/exit code, success and failure |
| JSON/tabular output | Lossless minification only | TOON for uniform tables ≥ 6 rows; row view over budget with raw recovery |
| Search | Coach advisory with generic text | Advisory names the concrete command; `aar q` on demand |
| Startup context | Doctor advice only | `aar ctx` plan/apply/restore (OPTIONAL) |
| Model/effort/cache TTL | Advice | `aar profile apply` / `aar launch` (EXPERIMENTAL) |
| Learning | None | EXPERIMENTAL, off by default |
| Feedback | `aar metrics` | + `aar metrics --efficiency` |
| Context lifecycle | CTX notice + checkpoint | + `aar handoff` |
| Policy injected | — | +114 bytes (one line) |
| Hook overhead | baseline | see "Hook overhead" |

## Interactions

- **Coach × `aar q`**: the advisory only names the command; the model decides. A bounded search triggers no advisory (S7), so adoption without a stimulus is unproven.
- **`aar run` × native truncation / persisted-output**: `aar run` output is kept under the 30,000-char read-back limit, so Claude Code does not truncate or persist it (S5′b/d). Called outside `aar run`, large output is cut or persisted natively.
- **TOON × JSON minify**: TOON only when uniform, ≥ 6 rows, lossless and ≥ 10% smaller; otherwise minified JSON, otherwise raw. An over-budget row view is a lossy view, never silent: marker plus raw id.
- **Profiles × prompt cache**: changing the tool/plugin list invalidates the cache once; apply between sessions, not mid-session. With tool search, tool changes do not.
- **Learning × startup context**: ≤ 300 chars added at SessionStart only when enabled (default off).
- **Loop guard × polling**: unchanged; identical call + identical result + no edit, advisory only, one notice for an expected polling loop.
- **Compression × debugging**: stderr and error/warning lines are kept within the budget (stderr up to half the body budget; overflow is counted in the footer with the recovery command); the raw copy (decoded transcript) is recoverable with `aar raw show`; a view says so in the footer.

## Hook overhead

`benchmarks/hook_overhead.py`: wall time of one hook invocation, interpreter start included, v1.1.1 (`git archive`) vs HEAD, same synthetic inputs, N=40 per event, alternating order, 2 discarded warm-ups, throwaway `AAR_HOME` with the A8 `loop.json` (20 agents × 200 signatures). Single machine, Python 3 stdlib, no model [MEASURED]. Ms, median / p90.

| Event | v1.1.1 | HEAD | Δ median | Δ p90 |
|---|---|---|---|---|
| SessionStart | 51.1 / 57.3 | 58.3 / 68.5 | +7.2 | +11.2 |
| PostToolUse Bash (small output) | 71.1 / 81.0 | 71.0 / 78.9 | −0.1 | −2.1 |
| PostToolUse Read | 69.2 / 78.1 | 65.5 / 73.8 | −3.7 | −4.3 |
| PreToolUse Bash | 53.4 / 57.2 | 51.6 / 58.2 | −1.8 | +1.0 |

Only SessionStart is measurably slower; the other events are within noise. These are local timings, not a statement about session cost.
