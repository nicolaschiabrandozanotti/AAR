# Architecture

AAR has two halves: a **control plane** (policy text plus hooks that observe and sometimes block) and **worker agents** (subagents with fixed role, model and effort). Everything is plain files and a few Python scripts using only the standard library.

## Control plane

- **Injected policy.** On `SessionStart` (source `startup` or `clear`; not for `resume`/`fork`, which already carry it) the hook prints `runtime/policy.md` into the session context, with a pointer to `runtime/policy-detail.md` that the orchestrator reads on demand for complex or critical routes, escalation and checkpoint format. The orchestrator's communication mode block is appended only if it is not `normal`. Configuration is never injected into the model's context.
- **Hooks.** One command (`runtime/aar_hook.py`) is registered for: `SessionStart`, `UserPromptSubmit`, `PreToolUse` (Edit, Write, MultiEdit, NotebookEdit, Bash, Agent, Task, SendMessage, `mcp__*`), `PostToolUse` (Read, Grep, Glob, Bash, WebFetch, WebSearch, Agent, SendMessage, `mcp__*`), `PreCompact`, `PostCompact`, `SubagentStart` and `SubagentStop` (only `aar:*`), and `PostToolUseFailure` (SendMessage). Each call has a 5 s timeout. The hook is **fail-open**: any error, a missing Python, a lock timeout or `aar off` makes it exit 0 without output and never blocks the session.
- **State.** Per session, under `AAR_HOME/state/<session id>/`, updated under one lock: `state.json`, `canary.json`, `events.json`, `budget.json`, `ctx.json`, optional `task.json`, and `checkpoint.md`.
- **Edit enforcement.** For the main thread (not subagents), once the policy has been injected in the session, edits are denied unless the path is exempt (documentation such as `docs/`, `specs/`, README/CHANGELOG Markdown, the scratchpad, non-code files in the config directory, the session checkpoint) or an override is active (`aar allow-edit`, TTL 120 min by default). Global instructions (`<config dir>/skills`, `agents`) and plugin/hook/settings files need an explicit per-session override. Shell writes and MCP write tools are only detected heuristically and produce an advisory (counted, not blocked), except obvious shell writes to code files or instruction files, which are denied.

## Worker agents

Six agents in `plugin/agents/*.md`: scout, worker, researcher, implementer, reviewer, auditor. Model, effort and tools are in each file's frontmatter (that is what Claude Code uses; the `roles` keys in config are documentary). At `SubagentStart` the hook injects the report-style block for the role's communication mode. Each agent must end its report with a `status:` line.

## Task ownership and context locality

For implementation work the orchestrator does only enough discovery to decide the route, then gives one `aar:implementer` the whole operation. The implementer reads the files it edits itself, and delegates broad discovery to `aar:scout`. This keeps discovery output out of the main context. The orchestrator evaluates the result and does not touch the code afterwards. In large tasks, one owner per coherent unit; several implementers only with disjoint file ownership. A discovery budget (`budget_ops`, `budget_tokens_est`) emits one advisory per turn when the main thread's direct discovery grows.

## Worker reuse

Follow-ups are sent to the same agent with `SendMessage` containing only new findings and pending criteria. The hook counts successful resumes and errors, and warns when the target agent's last context exceeded `reuse.max_context_tokens`. A fresh agent is used if the original is degraded or cannot be resumed.

## Handoffs

Briefs carry references, not content. Reports are short and structured (`status:` plus role-specific fields). At `SubagentStop` the hook reads the report from the agent transcript and judges only its shape (a `status:` line); it does not evaluate correctness. If no `SubagentStop` arrives within `handoff.pending_turns` turns the check is `NOT_CHECKED`.

## Lifecycle and checkpoints

Per task: first prompt gets a synthetic task id (`AAR-T-xxxxxx`; only its hash is stored). When context level reaches WARNING the orchestrator receives a notice to write a checkpoint and recommend `/compact` or `/clear`; AAR never runs either. After `PreCompact` active checks become STALE; after `PostCompact` the summary is checked for the task id and constraints, and the next prompt gets a new id. On `SessionStart` with source `compact` or `resume` a valid checkpoint (same workspace) is pointed to, marked as history. Session state older than `retention_days` is removed at startup.

## Telemetry

Local only. Hooks keep counters (enforcement blocks, policy violations, resumes, errors, compactions). `aar metrics` reads Claude Code's own transcripts under `<config dir>/projects` for token usage per model and agent, and prints estimated API list cost; it never prints prompts or replies. Manual outcome marks are stored as `outcome.json`.

Since 1.1.0 the hooks also keep loop-guard counters (`loop_repeats`, `loop_advisories`, `dup_reads`) and, if the experimental Bash output filter is on, `output_filter_applied` / `output_filter_bytes_saved` (shown as "stdout bytes removed (not a cost measure)") in `events.json`; the statusline stores the last rate-limit percentages in `ctx.json`. `aar metrics` adds per-model thinking tokens, efforts and 5m/1h cache writes, and `aar doctor` gains read-only `context` and `cache` subcommands that read transcripts and settings. Details in [efficiency-engine.md](efficiency-engine.md).

## Retention

Raw outputs (`AAR_HOME/raw`, only when the experimental output filter is on) and session state (`AAR_HOME/state/<sid>`) are purged opportunistically: on every main-thread SessionStart (raw files older than `output_filter.raw_retention_days`, default 3) and, for raw files, also when a new raw file is written in a running session; session state directories not modified for `retention_days` (default 14) only on a SessionStart with source `startup` (not resume, clear or compact). There is no guaranteed deletion after 3 or 14 days: if no session runs, the files stay. For a guarantee, delete `AAR_HOME` yourself.

## Active optimization modules (1.2.0)

All stdlib, no network, no model calls; a failure falls back to the raw behavior. Contract: [active-optimization.md](active-optimization.md). Operational smokes pending ([smoke-1.2.md](smoke-1.2.md)).

| Module | CLI | Status |
|---|---|---|
| `runtime/serialize.py` | `aar fmt` | ACTIVE. Raw, minified JSON or TOON subset; TOON only if decoded and compared equal. |
| `runtime/runwrap.py` | `aar run`, `aar raw show` | ACTIVE. Command wrapper: keeps errors and exit code, raw copy under `AAR_HOME/raw/run`. |
| `runtime/retrieval.py` | `aar q` | ACTIVE. Budgeted search (git grep or Python walk; rg only with `--backend rg`, EXPERIMENTAL) with explicit omissions. |
| `runtime/profiles.py` | `aar ctx`, `aar profile`, `aar launch` | OPTIONAL. Project-local, backed up, dry run by default. |
| `runtime/learn.py` | `aar learn` | ACTIVE. Per-project facts from structured hook fields. |
| `runtime/handoff.py` | `aar handoff` | ACTIVE. Checkpoint and resume line; never runs `/clear`. |
| `runtime/doctor.py` | `aar doctor ...` | ACTIVE. Read-only audits. |
| `plugin/bin/aar` | bare `aar` on the Bash PATH | ACTIVE. Shim to `runtime/aar.py` of the same install. |

## Interactive UX layer (1.3.0)

Thin layer over the modules above, detail in [interactive-ux.md](interactive-ux.md). Manual plugin skills (`plugin/skills/<name>/SKILL.md`, `disable-model-invocation: true`) pre-execute read-only `aar ux ...` commands and talk to the user with `AskUserQuestion`; mutations are two-step (`preview` writes a plan file and returns a token that is the hash of that file; `apply` re-checks it and the target's `before_sha`) and pass through Claude Code's permission prompt.

| Module | Role |
|---|---|
| `runtime/ux.py` | `aar ux menu|settings`: menu pages, en/es strings, curated settings; dispatches the rest. |
| `runtime/ux_optimize.py` | `aar ux optimize|restore`: scan, classification, preview/apply over `profiles.py`, restore list. |
| `runtime/lifecycle.py` | Signals, state, deduplicated notice; called from the `UserPromptSubmit` branch of `aar_hook.py`; `aar ux lifecycle status|snooze`. |
| `runtime/handoff.py` | `--json`, sections, redaction, `--stdin-json`. |

State added under `AAR_HOME`: `ux/plans/<token>.json` (0600, short-lived) and `lc_*` keys in the session `state.json`.

## Security boundaries

Native Claude Code permissions are the real boundary. AAR hooks are heuristic guardrails, not a sandbox. See [SECURITY.md](../SECURITY.md).

## Diagrams

### Flow of one task

```mermaid
flowchart TD
    U[User prompt] --> H1[UserPromptSubmit hook: task id, canary notices, CTX notice]
    H1 --> O[Orchestrator classifies request]
    O -->|conceptual / targeted lookup| A[Answers directly]
    O -->|broad search| S[aar:scout]
    O -->|mechanical change| W[aar:worker]
    O -->|implementation / bugfix / refactor| I[aar:implementer owns the operation]
    I -->|broad discovery| S
    S --> R[Report with status line]
    W --> R
    I --> R
    R --> SS[SubagentStop hook: handoff canary]
    SS --> E{Orchestrator evaluates}
    E -->|gaps| M[SendMessage to the same agent]
    M --> R
    E -->|non-trivial or risky| V[aar:reviewer / aar:auditor]
    V --> E
    E -->|done| D[Answer to user]
```

### Hook events to state and canaries

```mermaid
flowchart LR
    SSt[SessionStart] -->|policy, checkpoint pointer, prune old state| ST[(state.json)]
    UPS[UserPromptSubmit] -->|task id hash, turns, budget reset| ST
    UPS -->|reads| CTX[(ctx.json from statusline)]
    PRE[PreToolUse] -->|deny or advisory| EV[(events.json)]
    PRE -->|scope check| CN[(canary.json)]
    POST[PostToolUse] -->|discovery budget, SendMessage reuse| ST
    POST --> EV
    SAS[SubagentStart] -->|mode block| AG[aar:* agent]
    SAP[SubagentStop] -->|handoff| CN
    PC[PreCompact] -->|checks become STALE| CN
    PoC[PostCompact] -->|compaction check| CN
    SSt -->|recovery check after compact/resume| CN
    CN --> SL[Statusline]
    EV --> SL
    ST --> SL
    SL -->|level| CTX
```
