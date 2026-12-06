# Interactive UX (1.3.0)

AAR 1.3 adds a native Claude Code front end to the existing engine: manual `/aar:*` slash commands, a menu (Control Center), a guided optimizer, a context lifecycle manager and structured handoffs. It is a thin layer: each skill runs an `aar ux ...` (or existing `aar ...`) read-only command, shows the result, and asks with `AskUserQuestion`. Nothing new runs in the background, no new dependency, server, MCP, daemon or periodic model call. Defaults are unchanged (profile `balanced`; `run.enabled`, `output_filter.enabled`, `learn.enabled` off).

Validation status: see Limitations. Interactive `AskUserQuestion` was exercised only partly by the maintainer; apply and restore through it are covered by deterministic tests.

## Commands

All are manual (`disable-model-invocation: true`): the model never invokes them by itself and their descriptions are not loaded at startup.

| Command | What it does | Writes |
|---|---|---|
| `/aar:menu` | Control Center: pick any function from a menu | no |
| `/aar:optimize` | Scan plugins, skills and connectors, preview, apply with confirmation | after confirmation |
| `/aar:config` | Curated AAR settings with purpose and risk | after confirmation |
| `/aar:skills` | Optimizer filtered to user/project skills | after confirmation |
| `/aar:plugins` | Optimizer filtered to plugins | after confirmation |
| `/aar:metrics` | Token and cost metrics, labelled by meaning | no |
| `/aar:doctor` | Install and context diagnostics | no |
| `/aar:learn` | Explain and inspect learned facts (opt-in feature) | after confirmation |
| `/aar:statusline` | Preview or install the AAR statusline | after confirmation |
| `/aar:context` | Context health; prepare clear or compact (never runs them); snooze | handoff / snooze only |
| `/aar:handoff` | Write a checkpoint and print the resume line | checkpoint file |
| `/aar:restore` | Undo a previous optimization | after confirmation |
| `/aar:help` | Bilingual command table and feature map | no |
| `/aar:aar-status` | Legacy 1.2 status command, kept | no |

`/aar:*` is the plugin namespace: a user's own skill with the same name does not collide.

## Control Center

`/aar:menu` shows pages of at most 4 options (the `AskUserQuestion` limit; header at most 12 characters). Page 1 has four groups, each opening a page with its entries plus Back:

```
What do you want to do with AAR?
  Optimize & context | Settings & statusline | Insights | More...
Optimize & context: Optimize context | Context lifecycle | Backup and restore | Back
Settings & statusline: Runtime settings | Skills and plugins | Statusline | Back
Insights: Efficiency dashboard | Operational learning | Diagnostics | Back
More...: Help | Exit | Back
```

(Real output of `aar ux menu --lang en`.) Back returns to page 1; Esc or an unrecognised "Other" answer cancels with "nothing changed". Languages are `en` and `es`: `--lang`, else config `ux.lang` (`auto` picks `es` when `LC_ALL`/`LANG` starts with `es`). Skills also tell the model to answer in the user's language.

Headless fallback: `AskUserQuestion` exists only in the interactive terminal (absent in `claude -p`). If it is unavailable, or the answer is empty or ambiguous, a skill prints a numbered text menu and stops. It never mutates anything in that path.

## Optimizer wizard

`/aar:optimize` reads the project's transcripts (default last 14 days) and the installed inventory, then classifies each component:

| Class | Meaning | Selectable |
|---|---|---|
| RECOMMENDED | 0 uses and at least 5 sessions observed (`MIN_SESSIONS`); preselected | yes |
| CANDIDATE | 0 uses but fewer than 5 sessions: sample too small; not preselected | yes, informed manual selection |
| PROTECTED | AAR itself, a name containing "security", an opaque plugin (hooks/MCP), or named in `CLAUDE.md` or config `ux.protect` | no |
| IN_USE | used in the observed sessions | no |
| UNKNOWN | no verified lever (agents, MCP, individual plugin skills) or no measurable size; inspect only | no |

Recommendations need `MIN_SESSIONS` (5) sessions; below that every unused component is only a CANDIDATE and the scan says so. Selection is by id (`c1`, `c2`...) taken from the scan JSON, never by name; an id that is PROTECTED, IN_USE, UNKNOWN or unknown is rejected and no plan is written. If a plugin and one of its skills are both selected, the tokens are counted once.

Two-step mutation:

1. `preview` binds the selection to the scan (`scan_sha`, mandatory: a stale scan is rejected), writes a plan file (`AAR_HOME/ux/plans/<token>.json`, 0600) and returns a token, the hash of that exact file.
2. `apply --token T` refuses if the file no longer hashes to the token, is older than 3600 s, belongs to another project, no longer matches its selection (strict re-check: every change must be one the optimizer builds from the selection), or if `settings.local.json` changed since the preview. Then it applies through the existing backed-up `profiles.apply_plan`, verifies, deletes the plan and returns the restore id.

The skill shows the exact preview, asks an explicit yes/no naming the token, and only then runs `apply` (not in `allowed-tools`, so Claude Code's native permission prompt is a second gate).

Estimates are `ESTIMATE` description tokens (characters / 4), not billing. Example, synthetic fixture mirroring a real inventory (test fixture of `tests/test_ux_optimize.py`, not a live project):

```
before 4996  removed 2341  after 2655  (46.86 %)   [#########...........]
disable plugins: antislop 304, code-simplifier 43, modern-web-guidance 428, pr-review-toolkit 1566
PROTECTED: aar, sec-security, opaque (hooks/MCP)   IN_USE: used
scope: project-local settings.local.json   restart required
```

Scope and worktrees: only `<project>/.claude/settings.local.json` is written, never global settings. The scan reports whether the cwd is a worktree and its main checkout; a plan made in project A cannot be applied in B.

### Per-component support

| Component | Lever | Notes |
|---|---|---|
| Plugin | enable / disable (`enabledPlugins`) | its skills, agents, commands, hooks and MCP stop loading |
| User or project skill | `name-only`, `user-invocable-only`, `off` (`skillOverrides`) | |
| Plugin skill, individually | not supported | `skillOverrides` ignores plugin skills; disable the plugin instead |
| MCP server | inspect only | enable/disable keys exist but their value format is unverified; MCP management is not supported in 1.3 |
| claude.ai connectors | all-or-nothing (`disableClaudeAiConnectors`) | one component, risk medium |
| Agents | inspect only | |

## Context lifecycle manager

Runs inside the existing `UserPromptSubmit` hook: no subprocess, one bounded tail read of the transcript at most, never raises into the hook. It reads signals (`ctx.json` from the statusline, else the last usage in the final 64 KiB of the transcript, else silent), compactions, canary state, loop warnings, cache cold, active agents, checkpoint age and token growth per turn.

States: HEALTHY, MONITOR, WARNING, DEGRADED, CRITICAL, EXHAUSTED. Base level from percent (50 / 70 / 85 / 95) and `abs_tokens`. DEGRADED needs context-side evidence (a compaction or level at least WARNING) together with failed canary checks, or repeated tool loops at WARNING or above.

Notify rules:
- HEALTHY and MONITOR never notify.
- WARNING notifies only if growth projects CRITICAL within 5 turns, or a compaction already happened, or there is no recent checkpoint.
- CRITICAL, DEGRADED and EXHAUSTED notify.
- Suppressed while snoozed and while an `aar:implementer` or `aar:worker` is active (deferral), except EXHAUSTED, which always breaks through.
- A notice with the same state, action and reasons is not repeated within the cooldown: `lifecycle.cooldown_turns` (6) turns OR `lifecycle.cooldown_minutes` (20) minutes, whichever still covers it. A higher state or a new reason notifies at once. Dropping below WARNING resets the memory.
- Snooze: `aar ux lifecycle snooze [MINUTES]` (default `lifecycle.snooze_minutes`, 30).

AAR never runs `/clear` or `/compact` (hooks cannot call tools or slash commands). The notice only recommends; the model is told to ask once with `AskUserQuestion` (Prepare clear, Prepare compact, Remind me later, Continue working, Inspect details). Prepare means `/aar:handoff` first. With no `AskUserQuestion` (headless) the model states the recommendation in one line and continues. Real rendering (synthetic signals):

```
AAR Context Warning - CTX CRITICAL
Context: 88% (352k tok)
Compactions: 1
Health: CRITICAL
Active implementations: none
Reason: context CRITICAL; 1 compaction(s); growth projects CRITICAL within 5 turns
Recommended action: prepare a compact (handoff first)
If the AskUserQuestion tool is available, ask once with options: ... Never run /clear or /compact yourself. ...
```

## Handoff protocol versus context health

Two different things were conflated in 1.2: whether a subagent followed its reporting contract, and whether the context is healthy.

Handoff judgement per subagent: `PASS` (valid `status:` line), `FORMAT` (no valid line, but exactly one unambiguous `status: PASS|REWORK|BLOCKED|PARTIAL` inside the first 15 lines; the status is recovered and recorded, never written as PASS), `FAIL` (no status, or conflicting statuses). Only FAIL feeds context signals (`handoff_fails`); FORMAT counts in `protocol_fails` and never causes DEGRADED or a clear/compact recommendation.

Statusline and `ux lifecycle status --json` show four separate dimensions: `ctx <pct>% <STATE>` (context health), `canary N/6 checked` (coverage, not a pass rate), `proto N fmt` (protocol deviations), and `FAIL <names>` only for real failures.

Real evidence case (v1.2.0, during this development): statusline `CANARY FAIL 2/6` at ctx 26% HEALTHY and 0 compactions. The handoff check had failed for an `aar:researcher` whose first line was `Reporte para Alex (...). status: PARTIAL. ...`: the status is present and unambiguous but mid-line after a preamble (a user-level instruction asked every reply to name the user). That is a format deviation, not a lost status and not context degradation; under 1.3 it is FORMAT with status PARTIAL recorded. The agent contracts now say the first line of the final report is exactly `status: ...` and greetings or names go after it.

`SubagentStop` with `{"decision":"block","reason":...}` (asking the agent to re-emit its report once) was evaluated and is NOT implemented. It was not verified for Claude Code 2.1.337 in this development, the plan's rule is to implement it only if verified, FORMAT recovery already keeps the status, and it would add a model round trip per deviating agent.

## Handoff

`aar handoff --json` (skill `/aar:handoff`) writes a checkpoint and returns `{checkpoint, workspace, task_id, branch, head, modified_files, tests, resume_line, verified, warnings}`. Checkpoint sections: header (`workspace:` first line, branch, HEAD), `git status --short`, then model-provided Goal, Constraints & decisions, Pending, Known issues, Next action (data, each capped at 2000 characters; a pasted previous-checkpoint header is neutralised). The model passes summaries with `--stdin-json` (one JSON object on stdin, 64 KiB max, keys goal/next/notes/pending/issues) so no text reaches a shell command line; the `--goal`/`--next` flags still exist and exclude `--stdin-json`.

Redaction is best-effort: API-key/token/secret/password/authorization assignments, `sk-`, `gh*_`, `github_pat_`, `glpat-`, `xox*-`, `AKIA` patterns and PEM private-key blocks are masked before writing. It will miss secrets with other shapes; do not rely on it.

`verified` is true when the checkpoint was re-read and its first line names the current workspace, that is, when the SessionStart "Previous checkpoint" pointer can find it automatically. Warnings: an `aar:*` subagent is active or the tree has uncommitted changes (active work recovery is not guaranteed). The resume line authorises nothing; the checkpoint is data.

## Settings

`/aar:config` edits only these keys (validated against narrower ranges than the engine), each shown with current value, default, purpose and risk: `profile` (balanced, economy, precision), `search_coach.mode`, `loop_guard.mode`, `loop_guard.threshold` (2 to 10), `cache.cold_notice`, `abs_tokens.monitor|warning|critical`, `lifecycle.cooldown_turns` (1-50), `lifecycle.cooldown_minutes` (1-240), `lifecycle.snooze_minutes` (5-480), `retention_days` (1-365), `output_filter.enabled` (experimental), `ux.lang`. Shown read-only: output style per role, statusline state, `learn.enabled` (use `/aar:learn`), local model/effort/TTL profile (`aar profile apply` preview).

Excluded on purpose (CLI only, security-relevant): `run.enabled`, `roles.*`, `prices_usd_per_mtok`. `ux.protect` is hand-edited in `config.json`.

## Restore

`/aar:restore` lists this project's restore points with state `clean`, `modified-since` or `restored`. Restore is whole-file: `settings.local.json` returns to its exact bytes from before the apply, discarding any later edit to that file. Command: `aar ctx restore --id ID`. If the state is `modified-since`, the skill warns what would be lost and adds `--force` only after a separate explicit confirmation.

## Security

- Two gates for any mutation: the skill's explicit confirmation naming the token or id, then Claude Code's native permission prompt (mutating commands are not in `allowed-tools`).
- `allowed-tools` lists only exact read-only or preview commands (`python3 "${CLAUDE_PLUGIN_ROOT}/runtime/aar.py" ux ...`); never `apply`, `restore`, `set`, `forget`, `--apply`, `Bash(aar *)` or `Bash(python3 *)`.
- Names, descriptions and file contents are data. Skills pass ids from the JSON (`c1`...), never names, into commands; ids are resolved in Python.
- Mutation targets are limited to what the engine already writes: project `settings.local.json`, AAR config, the statusline entry (with backup) and AAR's own state. No global settings are touched by the optimizer.

## Compatibility

Claude Code 2.1.337 or later (plugin skills as `/aar:<name>`, `!` pre-execution, `${CLAUDE_PLUGIN_ROOT}` in `allowed-tools`), Python 3.9 or later, stdlib only. `AskUserQuestion` works in the interactive terminal only.

## Limitations

- `task_finished` is not wired to any signal: `prepare_clear` is recommended only after 1 or more compactions (and EXHAUSTED says handoff, then `/clear`), never because a task ended.
- Interactive `AskUserQuestion` was exercised by the maintainer (Claude Code 2.1.337, 2026-12-06, maintainer-reported) for plugin load, `/aar:menu` navigation, `/aar:optimize` multi-select, classification and per-component estimates. Apply and restore through `AskUserQuestion` were NOT completed in that interactive smoke and are covered by deterministic tests only.
- `/aar:menu` points to the next slash command instead of launching its flow.
- `SubagentStop` `decision: block` was evaluated and not implemented.
- Redaction in handoff is best-effort.
- MCP servers cannot be managed; plugin skills cannot be disabled individually; agents are inspect-only.
- Token figures are estimates (chars / 4); percentages are of the estimated description tokens, not of billing or of the whole context.
- A restart of Claude Code is needed for applied settings to take effect.

## Feature map

| Feature | Status |
|---|---|
| Lifecycle notices (deduplicated), protocol vs context health, statusline dimensions | automatic |
| Lifecycle recommendation to prepare clear/compact | advisory (never executed by AAR) |
| `/aar:*` commands, optimizer, restore, handoff, config edits | manual (each mutation confirmed twice) |
| `learn`, `aar run`, output filter | opt-in (off by default; output filter and learn EXPERIMENTAL) |
| Interactive `AskUserQuestion` pages | experimental (menu navigation and optimizer multi-select exercised interactively; apply and restore via `AskUserQuestion` covered by deterministic tests only) |
| MCP management, per-plugin-skill disable, agent disable, auto `/clear` or `/compact`, `SubagentStop` re-emit | unsupported |

## Overhead

Measured by `benchmarks/ux_overhead.py` against v1.2.0, output in [ux-overhead.json](ux-overhead.json) (single machine, synthetic state, 50 hook invocations per side, alternating): `policy.md` and startup-visible description bytes unchanged (all 13 skills are manual, so none is loaded at startup); hook latency difference within noise. The numbers are in the JSON; they support "no measurable startup or per-prompt cost beyond noise on this machine", not "zero overhead".
