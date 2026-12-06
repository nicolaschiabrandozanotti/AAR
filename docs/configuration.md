# Configuration

Defaults live in `plugin/runtime/defaults.json` and must not be edited (an update would overwrite them). Overrides go in `AAR_HOME/config.json`, managed with:

```
aar config show                  # effective configuration (defaults + overrides)
aar config validate              # list problems in config.json; exit 1 if any
aar config set KEY VALUE         # dotted key, validated; writes only if valid
```

Invalid values in `config.json` are ignored and the default is used, except an invalid communication mode, which becomes `compact`. Unknown keys are reported as errors. The configuration is read by the hooks and CLI and is never injected into the model's context.

## Keys

| Key | Type | Range | Default | Effect |
|---|---|---|---|---|
| `budget_ops` | int | 1 to 1000 | 8 | Direct discovery operations by the main thread in one turn before AAR suggests delegating to a scout (one notice per turn). |
| `budget_tokens_est` | int | 100 to 10,000,000 | 10000 | Same, by estimated size of tool output (bytes / 4). Either limit triggers the notice. |
| `abs_tokens.monitor` | int | 1000 to 10,000,000 | 150000 | Context tokens at which the level becomes MONITOR. |
| `abs_tokens.warning` | int | 1000 to 10,000,000 | 250000 | WARNING; the orchestrator is told to checkpoint and recommend `/compact` or `/clear`. |
| `abs_tokens.critical` | int | 1000 to 10,000,000 | 400000 | CRITICAL. Must satisfy monitor < warning < critical. |
| `retention_days` | int | 1 to 3650 | 14 | Age after which a session state directory becomes eligible for purge at SessionStart (no scheduled deletion: if no session runs, it stays); also the window for finding a previous checkpoint of the same workspace. |
| `statusline.wrap_command` | string | up to 1000 chars | `""` | A command whose output is prepended to the AAR statusline (set by `aar statusline install --wrap`). It is run through a shell with a 2 s timeout; set only commands you trust. |
| `recall.enabled` | bool | true/false | true | Task id injection and the recall, compaction and recovery canaries. |
| `recall.stale_turns` | int | 1 to 1000 | 10 | PASS results of handoff, recall, compaction and recovery become STALE after this many turns. |
| `handoff.pending_turns` | int | 1 to 100 | 3 | Turns to wait for a `SubagentStop` before the handoff check becomes NOT_CHECKED. |
| `reuse.max_context_tokens` | int | 1000 to 10,000,000 | 120000 | `SendMessage` to an agent whose last context exceeded this gets a warning suggesting a fresh agent. |
| `reuse.cold_advisory` | bool | true/false | true | `SendMessage` to an agent idle longer than its cache TTL (300 s, 3600 s if 1h caching was requested) with at least 30,000 tokens of context gets an advisory that resuming re-writes the context [ESTIMATE]. Never blocks. |
| `loop_guard.mode` | string | `off`, `record`, `advisory` | `advisory` (verified for activation in one smoke; `off` to disable) | Repeated identical tool call with the same result and no edit in between: `record` only counts (`loop_repeats`, `dup_reads`), `advisory` also adds one notice per signature. Never blocks. Covers main thread and subagents. |
| `loop_guard.threshold` | int | 2 to 20 | 3 | Consecutive identical occurrences (same call, same result, same edit epoch) that trigger the loop notice. |
| `output_filter.enabled` | bool | true/false | false | EXPERIMENTAL. Filters Bash `stdout` in PostToolUse (minifies JSON losslessly; otherwise keeps head, tail and error-like lines of large outputs and saves the full text under `AAR_HOME/raw/<sid>/`). Off by default: token savings may not lower the billed cost. |
| `output_filter.min_bytes` | int | 4096 to 10,000,000 | 16000 | Filtering applies only to stdout larger than this. |
| `output_filter.head_lines`, `output_filter.tail_lines` | int | 1 to 1000 | 40, 60 | Lines always kept at the start and the end. |
| `output_filter.raw_retention_days` | int | 1 to 365 | 3 | Age after which saved raw outputs become eligible for purge, at SessionStart and at write time in the same session. There is no guaranteed deletion after 3 days: if no session runs, the files stay. |
| `output_filter.raw_max_mb` | int | 1 to 1024 | 50 | Cap on raw copies per raw directory (`AAR_HOME/raw/<sid>/` per session; `AAR_HOME/raw/run` is shared by all sessions and projects); oldest files are deleted first, and an output larger than the cap is not filtered. Expired raw files are also purged at write time (opportunistic, like the SessionStart purge). |
| `cache.cold_notice` | bool | true/false | true | At a prompt after an idle gap longer than the cache TTL (5 or 60 min, from the last assistant entry) with context above `abs_tokens.monitor`, adds one CACHE cold notice per gap. ACTIVE; the token figure is an upper bound (a prefix shared with other sessions may still be cached). |
| `search_coach.mode` | string | `off`, `advisory` | `advisory` (verified for activation in one smoke; `off` to disable) | Contextual, once per pattern per session, never blocks or rewrites: recursive `grep` without `-l/-c/-m`, `cat` of a file over 64 KB, `find /` or `find ~` without `-maxdepth`, `\| head`/`\| tail` after a search/test command without `pipefail`, a Read over 1500 lines without range, Grep content over 200 lines, a large Bash search output. Mentions `ast-grep` (verified by `--version`) and the LSP tool when available. |
| `serialization.toon` | bool | true/false | true | Allow TOON (subset) in `aar fmt` / `aar run` when it is proven lossless and smaller; otherwise minified JSON or raw. |
| `serialization.toon_min_rows` | int | 2 to 10,000 | 6 | Minimum rows of a uniform array of flat records before TOON is considered. |
| `ux.lang` | string | `auto`, `en`, `es` | `auto` | Language of `/aar:*` menus and the lifecycle notice. `auto` picks `es` when `LC_ALL` or `LANG` starts with `es`, else `en`. |
| `ux.protect` | list of strings | up to 100 names | `[]` | Plugin or skill names (`name` or `name@market`, any case) the optimizer never proposes (class PROTECTED). Hand-edited in `config.json`; not settable from `/aar:config`. |
| `lifecycle.cooldown_turns` | int | 1 to 50 | 6 | Context lifecycle notice with the same state, action and reasons is not repeated within this many turns, or within `cooldown_minutes`. A higher state or a new reason notifies at once. |
| `lifecycle.cooldown_minutes` | int | 1 to 240 | 20 | See above. |
| `lifecycle.snooze_minutes` | int | 5 to 480 | 30 | Default for `aar ux lifecycle snooze [MINUTES]`. EXHAUSTED ignores snooze. |
| `lifecycle.growth_window` | int | 2 to 50 | 5 | Samples (turns) used to estimate context growth per turn; at most the last 10 are kept. |
| (footer) | | | | `aar run` footer fields: `exit=`, `A→B bytes`, `omitted N lines`, `collapsed N repeats`, `cut N chars from long lines`, `stdout as toon (rows K of N shown; view, not lossless)`, `stderr: N lines (K shown)`, `raw: aar raw show ID`. The raw copy is the decoded transcript (invalid UTF-8 → U+FFFD, trailing CR dropped, stderr lines prefixed `[stderr] `), not the raw bytes. |
| `run.enabled` | bool | true/false | false | Opt-in for `aar run` (it refuses with exit 2 otherwise; `aar raw show` keeps working). Off by default because Claude Code deny/ask rules and Edit/Read checks do not reach commands wrapped by it (SECURITY.md). Policy, agents and coach advisories name `aar run` only when true. |
| `run.budget` | int | 500 to 10,000,000 | 8000 | Default output budget of `aar run` (`--budget` overrides); output within it is replayed verbatim. |
| `retrieval.budget` | int | 200 to 1,000,000 | 6000 | Default output budget of `aar q` (`--budget` overrides). |
| `learn.enabled` | bool | true/false | false | EXPERIMENTAL opt-in (no live validation): per-project operational learning. `aar learn on` enables it, `aar learn off` disables it. |
| `learn.expiry_days` | int | 1 to 365 | 30 | Unseen facts expire after this many days. |
| `learn.min_evidence` | int | 1 to 100 | 3 | Observations (across at least 2 sessions) before a fact is used. |
| `profiles.<name>` | object | `model`, `effortLevel`, `subagentPromptCacheTtl` | economy, balanced (empty), precision | OPTIONAL. Project-local settings written by `aar profile apply NAME` into `<project-root>/.claude/settings.local.json` only (git root; main checkout in a worktree), with backup and manifest. Used by `aar profile apply NAME` / `aar launch NAME`; unrelated to the `profile` policy-rendering key below. |
| `profile` | string | `economy`, `balanced`, `precision` | `balanced` | EXPERIMENTAL. Renders the `Models (...)` line of the injected policy (model and effort per role, passed explicitly in the Agent call). `balanced` leaves the policy text unchanged; agent frontmatter always keeps the balanced default. |
| `communication.modes.<role>` | string | `normal`, `compact`, `caveman`, `caveman-lite`, `precision` | scout `compact`, worker `compact`, researcher `compact`, implementer `compact`, reviewer `compact`, auditor `precision`, orchestrator `normal` | Report style injected at `SubagentStart` for `aar:<role>`; the orchestrator's block is injected with the policy only if not `normal`. `<role>` is one of scout, worker, researcher, implementer, reviewer, auditor, orchestrator. |
| `roles.<role>.model` | string | non-empty | scout haiku, worker haiku, researcher haiku, implementer sonnet, reviewer sonnet, auditor opus | Documentary. The effective model is in `plugin/agents/<role>.md`. |
| `roles.<role>.effort` | string | `low`, `medium`, `high`, `xhigh`, `max` | scout low, worker medium, researcher medium, implementer medium, reviewer high, auditor high | Documentary, as above. |
| `prices_usd_per_mtok.<model>.in`, `.out`, `.cache_read`, `.cache_write_5m`, `.cache_write_1h` | number | >= 0 | see `defaults.json` | USD per million tokens used by `aar metrics` to estimate API list cost. A model may be set to `"N/A"`. |
| `prices_usd_per_mtok.<model>.tier_over_100k.*` | number | >= 0 | Haiku only | Prices for requests above 100k context tokens. |
| `prices_usd_per_mtok.<model>.source`, `.date` | string | any | documented in defaults | Provenance of the prices. |
| `_comment`, `prices_note`, `roles_note`, `communication_note` | string | up to 2000 chars | | Documentation only. |

Prices are API list prices, not subscription consumption, and may be out of date: override them if they differ from the current price list.

## Environment variables

| Variable | Effect |
|---|---|
| `AAR_HOME` | Data directory (overrides `CLAUDE_PLUGIN_DATA`). |
| `CLAUDE_CONFIG_DIR` | Claude Code config directory (default `~/.claude`). |
| `AAR_OFF=1` | Hooks exit immediately. |
| `AAR_PROJECTS` | Transcript directory read by `aar metrics` (default `<config dir>/projects`). |

## Runtime switches (files in `AAR_HOME`)

`OFF` (created by `aar off`), `ALLOW_MAIN_EDIT` (global edit override with expiry, `aar allow-edit [--ttl MIN]`, default 120 min), and per-session `state/<sid>/ALLOW_EDIT` (`aar allow-edit SID`).
