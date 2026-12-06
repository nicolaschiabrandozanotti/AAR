# Adaptive Agent Runtime (AAR)

A Claude Code plugin that gives the main session an orchestration policy and a set of role-based subagents. The main thread classifies each request, picks the cheapest route that is sufficient, and hands real work to the right agent with a compact brief. Hooks inject the policy, block code edits from the orchestrator, track discovery budget and context-health signals, and keep small local telemetry.

Version `1.2.0`. Licensed under Apache-2.0.

## The problem

In a long Claude Code session the main thread tends to do everything itself: wide searches, large reads, then the implementation. The context fills with discovery output, quality drifts after compactions, and cheap work is done by an expensive model. AAR does not make a model smarter. It tries to keep the main context small, send each kind of work to a suitable model/effort, and tell you when context health looks doubtful. Whether it saves anything on your workload is an open question: see [docs/benchmarks.md](docs/benchmarks.md).

## How it works

- **Orchestrator policy.** At session start a hook injects a short policy (`plugin/runtime/policy.md`) that makes the main thread classify the request (type, risk, uncertainty, reversibility) and choose a route: answer directly, do a targeted search itself, delegate a broad search to a scout, delegate a mechanical change to a worker, or hand an implementation to an implementer.
- **Early task ownership.** For implementation work the orchestrator does only the minimum discovery needed to choose scope, then (after the project's own phases and approvals) delegates the whole operation to one `aar:implementer`, which owns discovery, reproduction, change, tests and report.
- **Role agents** (`aar:*`), each with its own model and effort in its frontmatter.
- **Compact handoffs.** Briefs carry references (path:line, symbols, conclusions) rather than pasted content. Every agent ends with a `status:` line. Follow-ups go to the same agent via `SendMessage`; a fresh agent is used only when the original is degraded or cannot be resumed.
- **Context health.** An optional statusline shows context use, canary state, compaction count and enforcement blocks. At WARNING or worse the orchestrator is told to write a checkpoint and recommend `/compact` or `/clear` (it never runs them).
- **Canaries.** Cheap, model-free checks (see below).
- **Checkpoints.** A YAML checkpoint is written to the session state directory and offered back after `compact` or `resume`. It is historical and authorizes nothing.
- **Local telemetry.** Counters and metrics computed from Claude Code's own transcripts. Nothing leaves your machine.

See [docs/architecture.md](docs/architecture.md) for diagrams.

## Efficiency tools (1.1.0)

Design and decisions: [docs/efficiency-engine.md](docs/efficiency-engine.md).

- `aar doctor context`: read-only audit of startup context and of what has gone unused.
- `aar doctor cache`: prompt-cache diagnosis of a session (hit ratio, rebuilds and their inferred causes).
- Loop guard: default `advisory` (advisory, verified for activation in one smoke each; `aar config set loop_guard.mode off` to disable). Advisory note on repeated identical tool calls and duplicate reads (`loop_guard.mode`: `off`, `record`, `advisory`).
- Cache-cold notice: ACTIVE. One line when the cache has probably expired; its token figure is an upper bound (`cache.cold_notice`).
- Bash output filter: DISABLED (not applied to failing commands: Claude Code sends them through PostToolUseFailure; smoke S1 did not show replacement) (`output_filter.enabled`).
- `aar doctor context --startup`: per-component breakdown of the startup prefix.
- `aar evidence --base REF --run CMD ...`: compact evidence pack (commits, diffstat, budgeted diff, command results) for reviewers without a shell.
- Search coach: default `advisory` (advisory, verified for activation in one smoke each; `aar config set search_coach.mode off` to disable). One advisory per pattern per session for wide searches, whole-file reads and truncated pipelines (`search_coach.mode`).
- Reuse-vs-fresh advisory: note when resuming an agent whose cache has expired (`reuse.cold_advisory`).
- Git guard: a subagent's destructive git command is denied only while another implementer/worker is active ([SECURITY.md](SECURITY.md)).
- `profile`: experimental model/effort routing line (`economy`, `balanced`, `precision`; default `balanced`).

Status of each capability: [docs/efficiency-engine.md](docs/efficiency-engine.md). Keys: [docs/configuration.md](docs/configuration.md). Operational smoke: plan [docs/smoke-plan.md](docs/smoke-plan.md), results [docs/smoke-results.md](docs/smoke-results.md).

## Active optimization (1.2.0)

Design contract: [docs/active-optimization.md](docs/active-optimization.md). Operational smokes S5-S7 were run once (results in [docs/smoke-1.2.md](docs/smoke-1.2.md)); the only measured difference is S6, in prompt tokens (one prompt, one model; not bytes, not API list-price cost, not quota). No quota savings are claimed, and that models adopt `aar q` on their own is not demonstrated (S7 inconclusive).

- `aar run [--budget B] -- CMD` (OPT-IN: refuses unless `aar config set run.enabled true`; native deny/ask rules do not see the wrapped command, see SECURITY.md): runs a command, keeps errors, warnings, stderr (within the budget; overflow is counted in the footer with the recovery command) and the exit code, compacts large output, stores a raw copy (`aar raw show ID`; the decoded transcript: invalid UTF-8 becomes U+FFFD, stderr lines prefixed `[stderr] `). Footer fields when output is compacted: `cut N chars from long lines`, `stderr: N lines (K shown)`, `stdout as toon (rows K of N shown; view, not lossless)`. Status: ACTIVE when enabled (explicit, no hook involved).
- `aar q MODE ...` (`exists`, `count`, `files`, `grep`, `def`, `refs`, `outline`, `range`, `map`): budgeted search that states what was omitted. ACTIVE.
- `aar fmt`: lossless adaptive serialization (raw, minified JSON, TOON subset). ACTIVE.
- `aar ctx ...`, `aar profile apply`, `aar launch`: per-project reversible context and model profiles, dry run by default. OPTIONAL.
- `aar learn`: per-project operational facts from structured hook fields. EXPERIMENTAL, **off by default** (no live validation); `aar learn on` to opt in.
- `aar metrics --efficiency`, `aar handoff`: efficiency feedback and checkpoint plus resume line. ACTIVE.

Keys: [docs/configuration.md](docs/configuration.md). Privacy of the new stores: [SECURITY.md](SECURITY.md).

## Requirements

- Claude Code >= 2.1.337 (the only version tested).
- Python >= 3.9 as `python3` (or `python`), standard library only. If Python is missing, hooks do nothing (fail-open).
- `bash`: the hook command line uses `command -v` and runs through the shell Claude Code provides.

See [docs/compatibility.md](docs/compatibility.md) for platform status.

## Install

```
claude plugin marketplace add nicolaschiabrandozanotti/adaptive-agent-runtime    # or a local path to a clone
claude plugin install aar@aar
```

Restart Claude Code (or start a new session). Install from a versioned artifact (checksum-verified), upgrade, rollback and uninstall: [docs/install.md](docs/install.md).

## First use

1. Start a session. At the first prompt of a task a hook adds a `Task id: AAR-T-xxxxxx` line to the context; the orchestrator is asked to include it in briefs and checkpoints.
2. Ask for a real task (a bugfix, a feature). Expect delegation to `aar:implementer` instead of main-thread edits.
3. If the orchestrator tries to edit code, the edit is denied with a message. If you want it to edit inline, run `aar allow-edit` (see below).
4. Run `aar doctor` to check the installation.

### Running the CLI

After the first session with the plugin enabled, a stable `aar` script is installed in the plugin data directory (`AAR_HOME/bin/aar`, normally `~/.claude/plugins/data/aar-aar/bin/aar`). It always runs the currently installed plugin version:

```bash
python3 ~/.claude/plugins/data/aar-aar/bin/aar doctor        # the dir name is <plugin>-<marketplace>; check with: ls ~/.claude/plugins/data
```

Before that first session (or if the data directory is missing) run the script from the plugin cache:

```bash
python3 "$(ls -d ~/.claude/plugins/cache/aar/aar/* | tail -1)/runtime/aar.py" doctor
```

`ls | tail -1` sorts lexicographically and may pick the wrong directory if several versions are cached. If you use `CLAUDE_CONFIG_DIR`, replace `~/.claude` with it. A shell alias (`alias aar='python3 ~/.claude/plugins/data/aar-aar/bin/aar'`) makes it permanent. The CLI finds the plugin data directory (`AAR_HOME`) by itself. In the rest of this documentation `aar <cmd>` means this invocation.

Commands: `status`, `on`, `off`, `allow-edit [SID] [--ttl MIN]`, `deny-edit [SID]`, `config show|validate|set KEY VALUE`, `metrics ...`, `doctor`, `statusline [install|uninstall]`.

## Agents and routing

| Agent | Model | Effort | Tools | Use |
|---|---|---|---|---|
| `aar:scout` | haiku | low | Read, Grep, Glob, Bash | Read-only discovery: where is X, who calls Y, which files to touch |
| `aar:worker` | haiku | medium | Read, Grep, Glob, Edit, Write, Bash | Mechanical, tightly specified changes; returns BLOCKED instead of designing |
| `aar:researcher` | haiku | medium | Read, Grep, Glob, WebFetch, WebSearch | External docs/web research with sources |
| `aar:implementer` | sonnet | medium | Read, Grep, Glob, Edit, Write, Bash, Agent(aar:scout) | Features, bugfixes, refactors, with validation |
| `aar:reviewer` | sonnet | high | Read, Grep, Glob | Independent read-only review |
| `aar:auditor` | opus | high | Read, Grep, Glob, WebFetch, Agent(aar:reviewer) | Independent audit for critical work; architecture tradeoffs |

The model and effort come from each agent's frontmatter (`plugin/agents/*.md`). Default routes:

| Request | Route |
|---|---|
| Conceptual question | Main thread answers |
| Targeted lookup | Main thread |
| Broad search whose result only the orchestrator needs | `aar:scout` |
| Isolated mechanical change | `aar:worker` |
| Implementation, bugfix, feature, refactor | Early owner: `aar:implementer`, then review when logic is non-trivial or risky |
| Complex | Discovery, design (auditor if serious tradeoffs), disjoint-ownership subtasks (at most 4 in parallel), integration, `aar:reviewer` |
| Critical (security, auth, sensitive data, prod, destructive migration, concurrency, irreversible) | Risk analysis, controlled implementation, independent `aar:auditor`, rollback plan, explicit authorization before irreversible effects |

Escalation is evidence-based: one informed, different retry, then higher effort, then higher model; a degraded context gets a fresh agent before a bigger model; at most 2 retries per subtask, then ask the user.

## Communication modes

`communication.modes.<role>` sets the report style injected when an `aar:<role>` agent starts: `normal`, `compact`, `caveman`, `caveman-lite`, `precision`. Defaults: scout, worker, researcher, implementer and reviewer `compact`; auditor `precision`; orchestrator `normal` (injected only when not `normal`). An invalid mode is reported by `aar config validate` and treated as `compact`. Code, commands, paths, errors and numbers are never compressed.

`caveman` and `caveman-lite` are optional (`aar config set communication.modes.scout caveman`); the final screening was inconclusive about them because the scout was never invoked (see [benchmarks](docs/benchmarks.md)). The `caveman` mode uses the SKILL.md of the [Caveman](https://github.com/JuliusBrussee/caveman) project, bundled unmodified under `plugin/third_party/caveman` (Apache-2.0). See [NOTICE](NOTICE).

## Context health and statusline

The statusline is optional and not installed by default:

```
aar statusline install            # preview only
aar statusline install --apply    # backs up settings.json, changes only the statusLine key
aar statusline install --wrap --apply   # keep an existing statusLine as statusline.wrap_command
aar statusline uninstall          # restore the previous one
```

It prints model/effort, context percentage and tokens, a level (HEALTHY, MONITOR, WARNING, CRITICAL, EXHAUSTED, or DEGRADED / AAR OFF), canary summary, compaction count (`CMP`), enforcement blocks (`ENF`), rate limits if Claude Code reports them, and `CHECKPOINT ADVISED` from WARNING up. The level comes from the context percentage (50/70/85/95) and absolute token thresholds (`abs_tokens.*`). It points at a small shim in the data directory, so the command in `settings.json` does not change when the plugin is updated.

## Canaries

Canaries are mechanical checks; none calls a model.

| Check | What it verifies |
|---|---|
| `recall` | Briefs to `aar:*` / `SendMessage` include the current task id (this checks that the id is passed on; it does not test whether a model can recall information on its own) |
| `handoff` | A subagent's report contains a `status:` line (judged at `SubagentStop`); otherwise NOT_CHECKED after `handoff.pending_turns` turns |
| `compaction` | The `compact_summary` keeps the task id and any `constraints` in `task.json` |
| `recovery` | The checkpoint reinjected after compact/resume contains the task id |
| `instruction` | Edit-block and policy-violation signals (heuristic drift) |
| `scope` | Edits fall inside `scope` globs of an optional `task.json` |

Read them correctly: **a PASS does not prove that context is healthy, and a FAIL does not prove context rot.** They are signals that something may need a look. PASS entries become STALE after `recall.stale_turns` turns.

## Observability

```
aar metrics --last-session        # also --today, --week, --all, --session SID
aar metrics --routing | --summary | --models | --agents | --json
aar metrics --mark SID success|fail|partial [--note TEXT]
```

Tokens and subagent counts are read from Claude Code's own transcripts under `<config dir>/projects` and never print prompts or replies. Costs are **estimated API list prices** from `defaults.json`, not your subscription usage. `--mark` records a manual outcome so `--summary` can group sessions by it (observational, no control group, no causal claim).

## Working with a project methodology

AAR decides how work is distributed, not which phases exist. If the project uses SDD, TDD, OpenSpec, Spec Kit, superpowers or its own `CLAUDE.md`, that methodology decides phases, gates and reviews; the policy tells the orchestrator never to skip them. Files under `docs/`, `specs/`, `openspec/`, `.specify/`, `plans/` and Markdown/text README/CHANGELOG files are exempt from the edit block.

## Disable, update, uninstall

```
claude plugin disable aar@aar       # and: claude plugin enable aar@aar
aar off                             # soft switch: every hook exits immediately (also AAR_OFF=1); aar on to resume
claude plugin marketplace update aar && claude plugin update aar@aar
claude plugin uninstall aar@aar [--keep-data]
```

If you installed the statusline, run `aar statusline uninstall` before uninstalling the plugin; otherwise `settings.json` keeps pointing at the removed shim.

## Limitations

- Edit blocking is a heuristic on tool calls and shell commands, not a sandbox. See [SECURITY.md](SECURITY.md).
- The orchestrator can skip delegation or the scout: the policy is advice, and in the final screening Opus medium implemented a bugfix itself without delegating (and the scout was never invoked in the discovery cells).
- Interpreter bypass: `python - <<EOF`, `python -c`, `node -e`, `perl -e` and `ruby -e` can still write code from the main thread. AAR only counts and flags the obvious cases (heuristic telemetry, no block). See [SECURITY.md](SECURITY.md).
- The recall canary checks that the task id travels in briefs, and the live post-compact recall question only showed that the id was reinjected. Neither proves that a model recovers information on its own.
- Recovery (checkpoint reinjection after compact/resume) is covered by tests but was not validated in a live session.
- `caveman` and `caveman-lite` are untested in practice: the final screening never invoked the scout, so their effect is unknown. `compact` stays the default.
- Tested only on Linux with Claude Code 2.1.337 and Python 3.12 and 3.13. macOS, native Windows and WSL are experimental (never run); Python 3.9 to 3.11 are only syntax-checked. See [docs/compatibility.md](docs/compatibility.md).
- No stable `aar` command on `PATH` (see above).
- Agent behavior is model-dependent: the policy is advice the model follows, backed by hooks only where stated.
- Delegation has overhead and does not always pay off.

## Troubleshooting

Start with `aar doctor` and see [docs/troubleshooting.md](docs/troubleshooting.md).

## More documentation

[Architecture](docs/architecture.md) | [Configuration](docs/configuration.md) | [Install](docs/install.md) | [Compatibility](docs/compatibility.md) | [Troubleshooting](docs/troubleshooting.md) | [Benchmarks](docs/benchmarks.md) | [Security](SECURITY.md) | [Changelog](CHANGELOG.md)

Benchmarks are small pilots (n=1 per cell); no universal savings figure is claimed, and API cost estimates are not subscription consumption.

## Tests

```
python3 -m unittest discover -s tests
bash tests/install_isolated.sh     # temporary CLAUDE_CONFIG_DIR, no model calls
bash tests/release_validation.sh   # install/upgrade/rollback/uninstall scenarios, temporary config, no model calls
```

## License

Apache-2.0, see [LICENSE](LICENSE) and [NOTICE](NOTICE).
