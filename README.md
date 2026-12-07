<div align="center">

<img src="docs/assets/banner-en.svg" alt="Adaptive Agent Runtime — Less context. Smarter delegation." width="100%">

# Adaptive Agent Runtime

**Resource-aware orchestration for AI coding agents — currently built for Claude Code.**

<a href="https://github.com/nicolaschiabrandozanotti/AAR/releases/tag/v1.3.1"><img alt="release: v1.3.1" src="https://img.shields.io/badge/release-v1.3.1-3579b8?style=for-the-badge"></a>
<a href="LICENSE"><img alt="license: Apache-2.0" src="https://img.shields.io/badge/license-Apache--2.0-397a65?style=for-the-badge"></a>
<a href="docs/compatibility.md"><img alt="Python: stdlib" src="https://img.shields.io/badge/Python-stdlib-397a65?style=for-the-badge"></a>
<a href="docs/compatibility.md"><img alt="platform: Linux tested" src="https://img.shields.io/badge/platform-Linux%20tested-466080?style=for-the-badge"></a>
<a href="README.es.md"><img alt="language: Español" src="https://img.shields.io/badge/language-Espa%C3%B1ol-a45c32?style=for-the-badge"></a>

[Quick start](#quick-start) · [Control Center](#new-in-v130-control-center) · [Capabilities](#capabilities) · [Optional ecosystem](#optional-ecosystem) · [Evidence](#evidence) · [Safety and limitations](#safety-and-limitations)

</div>

AAR keeps the main session focused on decisions, delegates work according to scope and risk, and provides local tools to retrieve, compress and inspect information. It aims to reduce unnecessary work **without replacing your engineering methodology or weakening security**. It does not promise universal savings.

## Quick start

Requirements: Claude Code 2.1.337 (only version tested), Python 3.9+ (runtime tested on 3.12/3.13) and a POSIX-style shell. Linux is tested; macOS, native Windows and WSL are experimental.


```bash
claude plugin marketplace add nicolaschiabrandozanotti/AAR
claude plugin install aar@aar
```

Restart Claude Code, then verify the installation. The GitHub marketplace follows repository HEAD; the checksum-verified artifact is the recommended pinned installation. Remote marketplace installation has not been smoke-tested.

```bash
claude plugin list
python3 ~/.claude/plugins/data/aar-aar/bin/aar doctor
```

<p>
<a href="https://github.com/nicolaschiabrandozanotti/AAR/releases/tag/v1.3.1"><img alt="download: v1.3.1" src="https://img.shields.io/badge/download-v1.3.1-3579b8?style=for-the-badge"></a>
<a href="docs/install.md"><img alt="guide: install / rollback" src="https://img.shields.io/badge/guide-install%20%2F%20rollback-466080?style=for-the-badge"></a>
</p>

No extra API key, Python package or external service required. AAR uses your existing Claude Code access. To run the CLI outside Claude Code after its first session, use the Python shim above or add it to your shell PATH/alias; throughout this README, `aar` denotes that command.

## New in v1.3.0: Control Center

After restarting Claude Code, enter `/aar:menu`. All 13 new commands are manually invoked and their descriptions are not loaded at startup. Menus use AskUserQuestion in interactive mode and offer a non-mutating text fallback when that tool is unavailable.

<p align="center"><img src="docs/assets/control-center-en.svg" alt="Illustrated AAR menu and optimizer multi-select" width="100%"></p>

*Illustrative reconstruction based on the RC.3 interactive smoke; not a screenshot or a measurement of actual savings.*

| Command | Purpose |
|---|---|
| `/aar:menu` | Control Center; points to the next slash command. |
| `/aar:optimize` | Scan, multi-select, estimate, preview and confirm. |
| `/aar:skills` · `/aar:plugins` | Component-filtered optimizer. |
| `/aar:config` · `/aar:statusline` | Curated settings and statusline. |
| `/aar:metrics` · `/aar:doctor` | Local metrics and diagnostics. |
| `/aar:context` · `/aar:handoff` | Health, snooze notices and prepare continuity. |
| `/aar:learn` | Inspect and manage opt-in learning. |
| `/aar:restore` · `/aar:help` | Restore an optimization and get help. |

The optimizer distinguishes RECOMMENDED, CANDIDATE, PROTECTED, IN_USE and UNKNOWN. With fewer than five observed sessions, unused components are manual candidates, not automatic recommendations. Estimates cover description tokens (characters/4), not total context, cost or quota. Preview does not change project settings; it stores a token-bound local plan. Applying requires explicit confirmation and is subject to native permissions. Restore reverts the entire local settings file; review any later edits. Worktrees target the main checkout. Individual plugin skills and MCP management are not supported.

The Lifecycle Manager is always on and advisory: it considers context, compactions, canaries, active agents and checkpoints, deduplicates notices and supports snoozing. It never runs `/clear` or `/compact`. The statusline distinguishes canary coverage, format deviations and context health failures.

**Validation:** native menu, navigation, multi-select interface, classification and per-component estimates observed in RC.3 by the maintainer on Claude Code 2.1.337. Apply and restore through AskUserQuestion were not completed in that smoke; deterministic tests cover them. Task completion detection is not implemented. See the [interactive UX guide](docs/interactive-ux.md) and [CHANGELOG](CHANGELOG.md).

### v1.3.1 patch: operational reliability

Based on real development sessions. Fixes deduplication and classification of agent messages (resumed, queued, error and unknown), distinguishes continuations from potential corrections, improves session and worktree resolution, and reports UNKNOWN/NO DATA when usage evidence is missing. Write operations require an explicit session identifier or a validated environment session identifier.

Advisory policy recommends keeping the effective role and profile effort default, escalating when risk or technical complexity warrants it. Quality and security controls are preserved. No token, cost or quota savings have been measured for this patch.

**CLI change:** `aar metrics` without flags no longer selects the globally newest transcript. If multiple sessions are candidates and the current session cannot be identified, supply `--session ID`. Explicit `--today`, `--week` and `--all` ranges remain available. Queued messages do not confirm delivery; the evidenced-corrections metric remains heuristic.

[Details and compatibility](CHANGELOG.md#131---2026-12-07).

## Capabilities

| Capability | What it does |
|---|---|
| **Orchestration** | Routing policy, early task ownership, worker reuse and compact handoffs. |
| **Context and cache** | Doctors, cold-cache notices, canaries and checkpoints; never runs /clear automatically. |
| **Retrieval** | `aar q` offers nine modes, budgets, pagination and explicit omissions. |
| **Serialization** | `aar fmt` selects raw, compact JSON or a round-trip checked TOON subset. |
| **Context profiles** | `aar ctx` plans, explicitly applies and restores project-local settings. |
| **Observability** | Local metrics, optional statusline and compact evidence packages. |

<p align="center"><img src="docs/assets/routing-en.svg" alt="Adaptive task routing diagram" width="100%"></p>

The main session can answer small requests directly; broad discovery and implementation use the lightest sufficient route. Model and effort are declared in each agent's frontmatter, not guaranteed to be chosen optimally for every task.

<details>
<summary><strong>Meet the six role agents</strong></summary>

| Agent | Model | Effort | Responsibility |
|---|---|---|---|
| `aar:scout` | Haiku | low | Read-only discovery |
| `aar:researcher` | Haiku | medium | Research with sources |
| `aar:worker` | Haiku | medium | Scoped mechanical changes |
| `aar:implementer` | Sonnet | medium | Implementation, tests and handoff |
| `aar:reviewer` | Sonnet | high | Independent review |
| `aar:auditor` | Opus | high | Critical audits and architecture |

</details>

### Tools you can actually use

<p align="center"><img src="docs/assets/terminal-en.svg" alt="Illustrative terminal with AAR commands" width="100%"></p>

*Illustration, not a captured session.*


```bash
aar q grep TODO
aar fmt data.json
aar doctor context --startup
aar doctor cache
aar metrics --efficiency
```

The default search backend is git grep / Python; `rg` is opt-in and experimental. Search Coach and Loop Guard are advisory by default, not mandatory rewrites. Autonomous adoption of `aar q` remains unproven.

### Optional project profiles


```bash
aar ctx inventory
aar ctx plan -o plan.json
aar ctx apply plan.json   # dry run
aar ctx apply plan.json --yes
aar ctx restore
```

Review the plan before applying. Changes target the project's local settings, with backups; do not remove required security controls or project gates. Apply between sessions. Model/effort/cache-TTL profiles and operational learning remain experimental.

## Optional ecosystem

AAR is standalone. Install only the companions you need; these are independent projects, not mandatory dependencies or universally validated combinations.

| Companion | Why use it |
|---|---|
| [**Ponytail**](https://github.com/DietrichGebert/ponytail) | Minimal implementation guidance and statusline; AAR can wrap the existing statusline. |
| [**Concise**](https://github.com/o4f6bgpac3/concise) | Short, readable communication. An alternative to overlapping compression modes. |
| [**Superpowers**](https://github.com/obra/superpowers) | Design, planning, TDD, reviews and engineering discipline. |
| [**Caveman**](https://github.com/JuliusBrussee/caveman) | A compact style partly bundled in AAR; no separate install needed. |
| [**ripgrep**](https://github.com/BurntSushi/ripgrep) | Experimental retrieval backend; install using your platform instructions. |

<details>
<summary><strong>Optional installation commands</strong></summary>

#### [Ponytail](https://github.com/DietrichGebert/ponytail)


```bash
claude plugin marketplace add DietrichGebert/ponytail
claude plugin install ponytail@ponytail
```

#### [Concise](https://github.com/o4f6bgpac3/concise)


```bash
claude plugin marketplace add o4f6bgpac3/concise
claude plugin install concise@concise
```

#### [Superpowers](https://github.com/obra/superpowers)


```bash
claude plugin marketplace add obra/superpowers
claude plugin install superpowers@superpowers-dev
```

#### [Caveman](https://github.com/JuliusBrussee/caveman)


```bash
aar config set communication.modes.scout caveman
```

Ponytail may require Node.js; follow its upstream requirements. The Superpowers commands above use its development marketplace; the upstream README also documents the official marketplace. Check each project's current installation instructions. Install ripgrep from its [official guide](https://github.com/BurntSushi/ripgrep#installation).

</details>

### Keep your existing statusline


```bash
aar statusline install --wrap           # preview
aar statusline install --wrap --apply   # apply
aar statusline uninstall                # restore previous
```

Use wrapping to keep an existing statusline such as Ponytail. Without a previous statusline, use `aar statusline install --apply`. Concise and Caveman can overlap; start with AAR's default compact handoffs rather than stacking every compression mode. Superpowers and project-specific SDD/TDD policies still govern phases and quality gates.

## Evidence

<p align="center"><img src="docs/assets/benchmarks-en.svg" alt="Two isolated experiments: 75.6% fewer startup tokens; 80.4% fewer serialized bytes" width="100%"></p>

| Experiment | Observed change | Scope |
|---|---|---|
| S6 | 32,190 → 7,853 prompt tokens | One Haiku prompt, no built-in tools; mostly connector content. |
| S5′d | 38,935 → 7,638 bytes | One RC wrapper/serialization fixture, not tokens; not a comparison with native persisted-output. |
| TOON | 240/240 | Official fixtures within the declared subset; 324 outside it. |

These are historical, isolated results, not end-to-end savings. The encoder changed after RC.1; the size benchmark was not regenerated. Delegation can add cost and latency. API list-price estimates are not subscription-quota usage.

**No universal token, cost or quota savings claimed.**

[Full benchmarks](docs/benchmarks.md) · [Operational smoke results](docs/smoke-1.2.md) · [TOON conformance](docs/serialization.md)

## Safety and limitations

> [!IMPORTANT]
> AAR is a heuristic guardrail, not a sandbox. Native Claude Code permission checks and sandboxing remain the security boundary. **Never broadly allowlist AAR commands** (including `aar run` and `aar q`); wrapper execution and file retrieval may not be covered by native inner-command or Read deny/ask rules. Keep `aar run` disabled unless you understand and explicitly accept the limitation. Do not use broad permissions on untrusted repositories.

| Setting | Default |
|---|---|
| `profile` | balanced |
| `loop_guard.mode` / `search_coach.mode` | advisory |
| Lifecycle Manager | always on, advisory |
| `run.enabled` | false |
| `output_filter.enabled` | false |
| `learn.enabled` | false |

AAR sends no external telemetry. Local state and optional saved outputs can contain sensitive data; purging is opportunistic, not a scheduled deletion guarantee. Canaries are heuristic signals, not proof of context health. v1.2.0 had an unidentified intermittent failure (1 of 15 runs); another failure reported during v1.3.0 development did not recur in clean runs. For v1.3.1, 625 tests passed, 7 were skipped and none failed as reported; one additional file with 8 tests did not print a count and exited successfully. The wrapper's process termination has known limitations; see Security. Only Claude Code is supported as a host.

[Read the security policy](SECURITY.md) · [Compatibility](docs/compatibility.md)

## Maintenance


```bash
claude plugin marketplace update aar
claude plugin update aar@aar
```

For pinned installs, use the artifact installer rather than following marketplace HEAD. Restart after updates. If you installed the statusline, restore it before removing the plugin.


```bash
aar statusline uninstall
claude plugin uninstall aar@aar
```

See the [installation guide](docs/install.md) for backups, version switches, rollback and data retention.

## Documentation

| Guide | Guide |
|---|---|
| [Installation and rollback](docs/install.md) | [Architecture](docs/architecture.md) |
| [Control Center](docs/interactive-ux.md) | [Commands and limitations](docs/interactive-ux.md#limitations) |
| [Configuration](docs/configuration.md) | [Active optimization](docs/active-optimization.md) |
| [Troubleshooting](docs/troubleshooting.md) | [Compatibility](docs/compatibility.md) |
| [Security](SECURITY.md) | [Changelog](CHANGELOG.md) |
| [Detailed v1.2.0 reference](https://github.com/nicolaschiabrandozanotti/AAR/blob/v1.2.0/README.md) | [License and credits](NOTICE) |

Contributions are welcome: platform testing, reproducible workload comparisons, documentation and safer integrations. Report vulnerabilities privately as described in SECURITY.md. Apache-2.0; third-party credits in NOTICE.

<div align="center">

<img src="docs/assets/logo.svg" width="76" alt="AAR logo">

**Efficiency by design. Evidence before claims.**

[GitHub](https://github.com/nicolaschiabrandozanotti/AAR) · [Releases](https://github.com/nicolaschiabrandozanotti/AAR/releases) · [Español](README.es.md)

</div>
