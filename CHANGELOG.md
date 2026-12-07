# Changelog

All notable changes to this project are documented here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project aims to follow [Semantic Versioning](https://semver.org/).

## [1.3.1] - 2026-12-07

Reliability patch: no new engines, dependencies or features.

- Guard: relative Bash write targets after a literal leading `cd DIR &&` resolve against DIR; anything else (non-bash `$SHELL`, `;`/`||`/`|`, symlinked or CDPATH-dependent DIR, later builtins) fails closed (session cwd, as in 1.3.0).
- metrics: `sendmessage` = {resumed, queued, error, unknown}; `queued` = accepted, delivery NOT confirmed. `worker_reuse` = resumed (unchanged meaning). `sendmessage_failed` now = error only (queued acks are not failures; `unknown` is its own class). Repeated tool_result lines (after resume/compaction) are deduped by tool_use_id (a session showed 23 reuses instead of 20).
- metrics: corrections split into `continuation_count`, `new_delegations`, `messages_to_active_agents`, `corrections_evidenced` (HEURISTIC: an implementer/worker agent that was continued and whose final recorded status in state.json is PARTIAL/REWORK; at most one per agent; based on the final status, not temporal order; reviewer/auditor/scout/researcher excluded), `continuations_ambiguous` (no recorded status). `post_handoff_corrections` kept, DEPRECATED heuristic (counts continuations).
- Session resolution (metrics, doctor cache/context, handoff, lifecycle): explicit --session (must exist) > CLAUDE_CODE_SESSION_ID > the only candidate of the project (worktrees map to the main checkout) > UNKNOWN. Never the global newest; a set-but-unmatched CLAUDE_CODE_SESSION_ID is UNKNOWN, never another session. Writers (handoff checkpoint, lifecycle snooze) accept only an explicit existing id or the env id; the single-project-candidate fallback is read-only (metrics, doctor, status). `metrics --mark` requires an existing state dir or transcript. `aar metrics` without flags no longer reports the newest session of any project. --all/--today/--week unchanged.
- doctor context: memory/transcripts looked up under the cwd and main-checkout slugs; memory state present | observed_in_use | absent | unverifiable.
- metrics: `<synthetic>` assistant stubs (and zero-usage messages) no longer appear as an unpriced model or turn the total cost into N/A; a real unpriced model still does.
- Effort policy (advisory text only, +177 bytes in always-loaded policy.md/implementer description): implementer keeps Sonnet medium; high up front for risk, ambiguity or security/concurrency/data complexity, not for size alone; reviewer/auditor never lowered.
- Docs: known limitations / future work section in docs/efficiency-engine.md.
- statusline: all-zero current_usage with no percentage is NO DATA, not HEALTHY.
- Context health with no usage data: `NO DATA` (statusline) / `UNKNOWN` (lifecycle) instead of HEALTHY.

## [1.3.0] - 2026-12-06

Interactive UX over the existing engine. Defaults unchanged. Details: [docs/interactive-ux.md](docs/interactive-ux.md).

### Added
- Control Center and 13 manual skills `/aar:menu optimize config skills plugins metrics doctor learn statusline context handoff restore help` (plus legacy `/aar:aar-status`). All are `disable-model-invocation: true` (no startup description cost); en/es, text fallback when `AskUserQuestion` is unavailable.
- Optimizer wizard (`/aar:optimize`): per-component matrix with classes RECOMMENDED/CANDIDATE/PROTECTED/IN_USE/UNKNOWN and ESTIMATE token figures (chars/4); token-bound two-step confirmation; strict re-check of the plan before applying (stale, tampered, other-project or concurrently modified plans are refused); whole-file restore with `modified-since` state.
- Context lifecycle manager (advisory, always on, no enable switch): deduplicated notices with cooldown and snooze; `prepare_clear` recommended after 1 or more compactions and at EXHAUSTED (handoff, then `/clear`); defers while an implementer runs. AAR never runs `/clear` or `/compact`.
- Protocol vs context separation: handoff judgement PASS/FORMAT/FAIL (FORMAT = status recovered but not on its own line; it no longer counts as a context signal or yields DEGRADED); statusline shows context health, canary coverage, protocol format deviations and real failures separately. Output change: the canary segment `CANARY X n/t` is now `canary n/t checked ...`.
- Handoff: `aar handoff --json`, `--goal --next --notes --pending --issues`, `--stdin-json`; best-effort secret redaction; files written 0600.
- Curated settings (`/aar:config`) with validated ranges; config keys `ux.lang`, `ux.protect`, `lifecycle.cooldown_turns|cooldown_minutes|snooze_minutes|growth_window`.
- `benchmarks/ux_overhead.py` and `docs/ux-overhead.json`: `policy.md` identical and startup-visible bytes identical versus v1.2.0.

### Fixed
- Pre-existing since v1.2.0: `aar statusline install` preview (no `--apply`) and `statusline install -h` no longer repoint AAR_HOME/plugin_root or rewrite AAR_HOME/bin.
- Strict argument handling for `aar statusline`: `-h/--help` prints usage (exit 0, no side effects); unknown subcommands or arguments are a usage error (exit 2).

### Known limitations
- `/aar:menu` points to the next slash command instead of launching its flow.
- Interactive `AskUserQuestion` was exercised by the maintainer for plugin load, `/aar:menu` navigation, `/aar:optimize` multi-select, classification and per-component estimates (Claude Code 2.1.337, 2026-12-06, maintainer-reported). Apply and restore through `AskUserQuestion` were NOT completed in that interactive smoke and are covered by deterministic tests only.
- `task_finished` is not wired to the lifecycle.
- `SubagentStop` `decision: block` was evaluated and not implemented.
- MCP management is not supported.
- Handoff redaction is best-effort.

## [1.2.0] - 2026-12-06

Final release. Same scope as 1.2.0-rc.1 (artifact kept in dist/1.2.0-rc.1) plus the release-close fixes below; no new features.

In 1.2.0-rc.1, operational smokes S5-S7 and S5′ were run once on Claude Code 2.1.337 (5 invocations, USD 0.2813 API list-price equivalent; `docs/smoke-1.2.md`). The only measured difference is S6, in tokens (first-request prompt tokens 32,190 → 7,853, one prompt, one model, `--tools ""`) [MEASURED]; the USD figure is an API list-price equivalent, not quota or subscription spend; no quota savings are claimed and autonomous adoption of `aar q` by models is not demonstrated (S7 inconclusive). Design and status table: `docs/active-optimization.md`.

### Added
- `aar run [--budget B] -- CMD` and `aar raw show ID`: command wrapper that keeps errors, warnings and the exit code and compacts large output (ACTIVE; raw copy 0600 under `AAR_HOME/raw/run`).
- `aar q MODE ...`: budgeted search (`exists`, `count`, `files`, `grep`, `def`, `refs`, `outline`, `range`, `map`) with explicit omissions (ACTIVE).
- `aar fmt` and `runtime/serialize.py`: lossless adaptive serialization, raw / minified JSON / TOON subset (own implementation of the TOON format, `NOTICE`) (ACTIVE).
- `aar ctx ...`, `aar profile apply`, `aar launch`: project-local, reversible context and model profiles; dry run by default (OPTIONAL).
- `aar learn show|on|off|forget`: per-project operational facts from structured hook fields (EXPERIMENTAL, **off by default**: `learn.enabled` false, no live validation; `aar learn on` to opt in).
- `aar metrics --efficiency` and `aar handoff`.
- `plugin/bin/aar`: bare `aar` on the Bash PATH while the plugin is enabled. `claude plugin validate --strict` reports one warning for it (claude.ai refuses plugins with a `bin/` folder; Claude Code loads it); the install tests accept exactly that warning.
- Keys: `serialization.toon`, `serialization.toon_min_rows`, `run.budget`, `retrieval.budget`, `learn.enabled`, `learn.expiry_days`, `learn.min_evidence`, `profiles.<name>` (`docs/configuration.md`).
- One line in the injected policy (+114 bytes) and one in the implementer and scout prompts pointing to `aar run` / `aar q`.

### Fixed (found by smoke S5)
- `aar run` dropped a mid-stream stderr line of a failing command (S5b FAIL). stderr and error lines are now kept within the budget (stderr up to half the body budget; any overflow is counted in the footer with the recovery command); footer `stderr: N lines (K shown)`. Confirmed live in S5′b.
- Footer fields documented: `cut N chars from long lines`, `stderr: N lines (K shown)`, `stdout as toon (rows K of N shown; view, not lossless)`. The raw copy is the decoded transcript (invalid UTF-8 → U+FFFD, stderr lines prefixed `[stderr] `), not the raw bytes.
- Over-budget uniform tables are delivered as a TOON row view (lossy view, raw recovery via `aar raw show`); S5′d: 7,638 bytes instead of 38,935 live.

### Smoke findings (docs only)
- Hook `updatedToolOutput` replacement observed live on success (S5a); stdout reaches the hook pre-cut at 29,999 bytes and Claude Code persists large outputs natively (`<persisted-output>` preview), so the hook filter stays off (EXPERIMENTAL). Failure-path replacement is UNSUPPORTED by contract; `aar run` is the supported path (`docs/output-filter.md`).
- S6 PASS, S7 INCONCLUSIVE (no advisory fired), S5c PASS (`aar` bare command from plugin `bin/`).
- `benchmarks/hook_overhead.py`: median hook wall time v1.1.1 vs HEAD (`docs/active-optimization.md`).

### Audit fixes
- `aar run` is opt-in (`run.enabled`, default false): it refuses with exit 2 unless enabled (`aar raw show` unaffected), because Claude Code deny/ask rules and its Edit/Read redirect/`tee` checks match the literal command after stripping a fixed wrapper list that does not include `aar run`. Policy, `implementer`/`scout` agents and search-coach advisories no longer recommend `aar run` unless enabled; SECURITY.md updated.
- Guards: command segments also split on single `&` and `|&`; `aar run -c STR args` and `bash -c STR args` with `$0..$9`/`$@`/`$*` in STR fail closed; the wrapper is also recognised as `aar.py` and `python3 .../aar[.py] run`; `bash -ce`-style flags; `exec`, `stdbuf`, `setsid`, `ionice`, `builtin` prefixes. Known limits (not parsed): long options with a separate value, `env -S`, `env -C`, `git --git-dir`.
- Canary false positives (telemetry only, no guard weakened): a report whose first 15 lines carry `VERDICT: PASS|FAIL|REWORK|BLOCKED|PARTIAL|NO BLOCKER(S)` (any case, markdown decoration, optional salutation) is accepted as a handoff status (PASS/NO BLOCKER -> PASS, FAIL/REWORK -> REWORK); unknown verdict words, `VERDICT: NOT PASS` and late lines still fail. A Bash write to `/tmp`, `/var/tmp`, the system temp dir or `$TMPDIR` (outside the project cwd), or to a `$VAR` assigned once from a plain `mktemp`/`mktemp -d`, is not a policy violation; code extensions, protected and instruction paths stay denied, `-p`/`--tmpdir`, reassigned variables, `..` and other command substitutions keep the advisory.
- `aar q --backend rg` checked against real ripgrep 14.1.1 on a fixture (optional test with `AAR_RG_BIN`): the only divergence is dotfiles and dot dirs (`.env`, `.github/...`), which git grep / py search and rg does not because it runs without `--hidden` (deliberate). Documented, not changed; still EXPERIMENTAL and opt-in.
- `aar q` auto backend is git grep, then Python; rg only via `--backend rg` (EXPERIMENTAL).
- Profiles write the local settings file at the git main-checkout root (worktrees resolve to the main checkout), like Claude Code >= 2.1.211; a symlinked `.claude` is refused; warning when the file is not git-ignored.
- `aar run`: the child stays in the caller's process group; in-memory capture is capped and the rest streams to the raw file; the orchestrator edit/instruction guards see through `aar run -- CMD` and `aar run -c`.
- SessionStart runs its git call only when learning is enabled.
- `aar handoff` keeps the full previous checkpoint in `checkpoint.prev.md` (0600).
- Docs: Bash permission-rule caveat (SECURITY.md); learn store no longer lists exception class names.

### Changed
- Learning is new in 1.2 and opt-in (`learn.enabled` default false).
- Search coach advisories name the concrete `aar q` / `aar run` command.
- Release and install tests check the new runtime files and `bin/aar`, including from an extracted artifact.

## [1.1.1] - 2026-12-06

Patch over 1.1.0. No savings or performance figure is claimed (tokens, cost or quota).

### Changed: loop guard and search coach are now on by default
- `loop_guard.mode` and `search_coach.mode` default to `advisory` (advisory, verified for activation in one smoke each: S2 and S3 passed once, `docs/smoke-results.md`). **Upgrading from 1.1.0 turns these notices on.** To turn them off:
  - `aar config set loop_guard.mode off`
  - `aar config set search_coach.mode off`
- The output filter stays off.

### Fixed (canary false positives, reproduced from real local state)
- A subagent report that starts with a one-word salutation (`Alex: status PARTIAL.`, `Alex, status: PASS`, `**Alex** - status BLOCKED`) is accepted as a handoff status within the first 15 lines; the colon after `status` is optional only behind a salutation. `status: DONE`, `my status: PASS is great`, `Alex: all done` still fail.
- A basename `checkpoint*.md` (any case) is documentation-exempt like README/CHANGELOG, so the orchestrator writing an authorized checkpoint outside the project no longer counts policy violations. It does not override the protected paths (AAR_HOME and runtime dir, `settings*.json`, skills/agents, plugins/hooks, config `CLAUDE.md`, code extensions).
- A Bash write to a plain `$VAR`/`${VAR}` destination that the hook cannot expand and that the same command does not assign (`> "$OUT/notes.txt"`, `tee ${DEST}/a.txt`) no longer produces an advisory and a policy violation; the `instruction` check is recorded as `UNKNOWN` (detail `bash <verb> unresolved destination`, never the command) unless it is already `FAIL`. Command substitution (`$(...)`, backticks), variables assigned in the same command and undeterminable targets (`patch`, `git apply`, `rm` without operands) keep the advisory and the violation, and an unresolved target that ends in a code extension or lands in a global instruction directory is still denied.
- `checkpoint*.md` is not exempt inside a `.claude` directory (project `commands`, `agents`, `skills`).

### Added
- S2 (loop guard) and S3 (search coach) operational smoke with frozen criteria (`docs/smoke-s2-s3.md`), `benchmarks/smoke/check_transcript.py` verdicts PASS / FAIL / INCONCLUSIVE (exit 0 / 1 / 3) with optional `--aar-home`, `benchmarks/smoke/run_case.sh` (one invocation per case, never retries) and deterministic tests on synthetic transcripts. Not run yet.
- `scripts/install-from-artifact.sh`: verify the SHA256 of a release tarball, extract it into an immutable versioned directory (`~/.local/share/aar/releases/<version>` by default), register it with `claude plugin marketplace add` / `claude plugin install`; upgrade and rollback switch the `aar` marketplace to another release directory and keep the data directory. Dry run unless `--apply`. Tested in an isolated config dir (`tests/install_artifact_isolated.sh`).
- `scripts/build-release.sh` accepts `OUT_DIR` for the output location.
- `install-from-artifact.sh` captures `claude plugin list` before grepping (no SIGPIPE under pipefail), applies `--scope` to `marketplace add`, and after a failed switch says that the plugin is uninstalled and prints the command to reinstall the previous release. The checksum protects against corruption, not tampering (documented).

### Docs
- `docs/output-filter.md`: successful vs failing commands, Claude Code native truncation, stderr, local transcript vs what the model receives. The filter stays off; live replacement was never observed.
- `docs/install.md`: primary install, upgrade and rollback from versioned artifacts; a git checkout of a tag is a secondary option; `git reset --hard` is not a rollback mechanism.
- Retention wording in `docs/efficiency-engine.md`, `docs/configuration.md`, `SECURITY.md`, `docs/architecture.md`: raw outputs and session state are purged opportunistically (at SessionStart, raw files also at write time in the same session); there is no guaranteed deletion after 3 or 14 days when no session runs. Code unchanged.

## [1.1.0] - 2026-12-06

Final release of the 1.1.0 line. No savings or performance figure is claimed.

### Fixed
- Loop guard ignores the Bash `description` field in the call signature (identical commands with reworded descriptions were never counted).
- Cache-cold notice says "up to" (a prefix shared with other sessions may still be cached).

### Changed
- Loop guard and search coach default to `off` (EXPERIMENTAL) because the operational smoke did not demonstrate them.
- Docs no longer call JSON minify active (it runs only inside the disabled output filter).

### Capabilities
Status per capability: [docs/efficiency-engine.md](docs/efficiency-engine.md).

Active:
- Cache-cold notice (estimate is an upper bound)
- Reuse-vs-fresh advisory
- Git guard for concurrent owners
- Evidence pack (on demand)
- Startup breakdown (on demand)

Experimental (1.1.0 status; since 1.1.1 loop guard and search coach default to `advisory`, see above):
- Loop guard (`loop_guard.mode advisory` to enable)
- Search coach (`search_coach.mode advisory` to enable)
- Routing profiles (`profile`; default `balanced`, byte-identical to 1.0.1)

Disabled:
- Bash output filter (not applied to failing commands; smoke S1 did not show replacement)
- Compact serialization (JSON minify runs only inside the disabled output filter; TOON not enabled; CSV/TSV rejected)

### Smoke
- Operational smoke results: [docs/smoke-results.md](docs/smoke-results.md).

## [1.1.0-rc.2] - 2026-12-06

Release candidate. Status per capability and decisions: [docs/efficiency-engine.md](docs/efficiency-engine.md). No savings figure is claimed.

### Added
- `aar doctor context --startup`: per-component breakdown of the startup prefix (chars measured, tokens estimated, unattributed remainder). ACTIVE (on demand).
- `aar evidence`: compact evidence pack for reviewers without a shell; `--run` executes the commands passed. ACTIVE (on demand).
- Search coach (`search_coach.mode`, default `advisory`): one advisory per pattern per session; `pipe_head` is a PostToolUse rule. ACTIVE.
- Reuse-vs-fresh advisory for `SendMessage` to an agent idle past its cache TTL (`reuse.cold_advisory`, default `true`). ACTIVE.
- Git guard: targeted deny of destructive git commands by a subagent while another implementer/worker is active. ACTIVE.
- Routing `profile` (`economy`, `balanced`, `precision`; default `balanced`). EXPERIMENTAL.
- `output_filter.raw_max_mb` (default 50): per-session cap on raw copies.
- Offline tools: serialization bench (`benchmarks/serialization_bench.py`, `docs/serialization.md`), loop guard/coach replay (`benchmarks/replay_loop_guard.py`), smoke tooling (`benchmarks/smoke/`, `docs/smoke-plan.md`; the smoke itself has not been run).

### Changed
- Loop guard: Bash commands that write files count as edits; heredoc bodies are no longer parsed as redirects; `loop.json` is loaded only for handled tools. ACTIVE.
- Output filter: atomic raw writes, expired files purged at write time. DISABLED (off by default); replacement of the Bash output in a real session is not yet observed.
- Serialization: minified JSON only is ACTIVE; TOON is EXPERIMENTAL and not enabled; CSV/TSV REJECTED where types or nulls matter.
- Handoff canary tolerates markdown around the marker.
- Documentary only: guidance in docs; learned micro-skills, judge-model loop detection, indexes and proxies are REJECTED or deferred.

### Fixed
- `doctor context`: ast-grep and plugin-hooks detection; per-run hand-back counts and `N/A` for absent transcript fields.
- Search coach heuristics: heredoc/quote-aware Bash target parsing.
- Git guard counts only owners in the same worktree (recorded cwd vs the command target); `doctor context --startup` no longer crashes without hook context rows; arithmetic `$((1<<4))` is not a heredoc; `aar evidence` orders the diff code first, tests, then docs.

## [1.1.0-rc.1] - 2026-12-06

Release candidate. Design and decisions: [docs/efficiency-engine.md](docs/efficiency-engine.md). No savings figure is claimed; whether these features lower cost on your workload is not measured here.

### Added
- `aar doctor context`: read-only audit of what loads at startup (CLAUDE.md files and imports, auto memory, plugin skill/agent/command counts and description sizes, MCP server names, AAR's own share, observed startup tokens, optional tools) plus a usage-based pruning diagnostic. It prints only paths, sizes, counts and names, and never applies anything.
- `aar doctor cache`: deterministic prompt-cache diagnosis from transcripts (main thread and subagents): per-thread hit ratio, 5m/1h writes, thinking tokens, efforts and models, inferred causes of cache rebuilds, subagent cold starts and reuse after TTL expiry.
- Loop guard (`loop_guard.mode`, default `advisory`): notes repeated identical tool calls with the same result and no edits in between, and repeated reads of an unchanged file. It never blocks.
- Cache-cold notice (`cache.cold_notice`, default `true`): a one-line notice at prompt submit when the idle gap exceeds the cache TTL and the context is large.
- `aar metrics`: thinking tokens, efforts and 5m/1h cache writes per model; loop-guard counters and last rate-limit percentages per session (`N/A` when absent). Existing keys are unchanged.
- Statusline stores the last seen rate-limit percentages in the per-session state.

### Experimental (off by default)
- Bash output filter (`output_filter.enabled`, default `false`): lossless JSON minification, otherwise a head/tail/error-lines reduction of large Bash stdout. The raw output is saved locally and the full path is given in the filtered result. Any unsupported shape or failure leaves the original output untouched.

### Changed
- `PostToolUseFailure` also matches `Bash|Read|Grep|Glob|mcp__.*` (for the loop guard); the `SendMessage` handling is unchanged.
- Defaults keep 1.0.1 behaviour except the two advisory notices above, which are on.

## [1.0.1] - 2026-12-05

First public release. 1.0.0 was a local release candidate and was never published; its tarball and checksum are kept unchanged.

### Fixed
- Benchmark tests: `test_run` and `test_run_impl` read the run ledgers in directory order. When two runs of one test fell in different seconds, they wrote two `<timestamp>.jsonl` files and the test could pick the wrong record (7 failures in 60 runs). The ledgers are now read in name order, which is run order; no assertion changed.

### Security
- `benchmarks/testdata/stream-sample.jsonl` (a captured stream of a synthetic run, used by tests) carried real message, request, tool-use and session identifiers, thinking signatures, a credential expiry time and the account's rate-limit usage. They are replaced with synthetic values of the same shape; the tests are unchanged.

### Documentation
- Limits of the recall canary, the untested Caveman modes, the Python versions actually run (3.12, 3.13) and the `${CLAUDE_PLUGIN_ROOT}` substitution in `allowed-tools`.

## [1.0.0] - 2026-12-05 (local candidate, not published)

### Added
- Public documentation: README, architecture, configuration, compatibility, install, troubleshooting, benchmarks report, and SECURITY policy.
- Benchmark harness and fixtures (`benchmarks/`), including the AAR 1.0 final screening (13 runs, USD 6.02; see `docs/benchmarks.md`).
- NOTICE with third-party attribution.
- Heuristic telemetry for interpreter writes from the main thread (`python -`, `python -c`, `node -e`, `perl -e`, `ruby -e` that open a code file for writing): counted in `policy_violations` with an advisory; never blocks.
- `scripts/build-release.sh` (tarball, `SHA256SUMS`, release notes) and `tests/release_validation.sh` (isolated install, upgrade, rollback and uninstall scenarios).

### Changed
- Default report mode of `scout` and `worker` is `compact` (was `caveman`); `caveman` and `caveman-lite` stay available. The screening could not compare them because the scout was never invoked.
- `agents.jsonl` now records the real subagent effort, taken from the first in-agent hook that carries it, instead of leaving `UNKNOWN`.
- License is Apache-2.0 (previously declared as MIT in the plugin manifest). Full text in LICENSE; `license` set in `plugin.json` and the marketplace entry.

### Known limitations
- The orchestrator may skip delegation or the scout; the interpreter bypass is not closed; recovery was not validated in a live session; Windows and macOS are untested.

## [1.0.0-rc.3]

### Changed
- Policy, agent prompts, hook messages and CLI output are now in English.
- SessionStart installs a stable CLI at `AAR_HOME/bin/aar` that delegates to the current plugin version.

## [1.0.0-rc.2]

### Added
- Communication modes per role (`normal`, `compact`, `caveman`, `caveman-lite`, `precision`), injected at `SubagentStart`; bundled Caveman skill under `plugin/third_party/caveman` (Apache-2.0).
- Recall, compaction and recovery canaries based on a synthetic task id (only its hash is stored).
- Handoff judging at `SubagentStop`, and `SendMessage` reuse/error tracking with a context-size warning (`reuse.max_context_tokens`).
- Stable statusline shim and `aar statusline install|uninstall`.
- Tests for modes, recall and handoffs; installation test updates.

## [1.0.0-rc.1]

### Added
- Initial release candidate: orchestration policy injected by hooks, six role agents (`aar:scout`, `worker`, `researcher`, `implementer`, `reviewer`, `auditor`), main-thread edit blocking, discovery budget, context-level statusline, canaries, checkpoints, `aar` CLI (status, on/off, allow-edit, config, metrics, doctor), local metrics from transcripts, and an isolated install test.
