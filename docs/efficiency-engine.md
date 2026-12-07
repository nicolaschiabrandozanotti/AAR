# AAR Efficiency Engine (1.1.1) — design and decisions

> **1.2:** the canonical document for everything added in 1.2 (capability status table, v1.1.1 vs 1.2 matrix, interactions, overhead) is [active-optimization.md](active-optimization.md). This page is not duplicated there.

Goal: lower the total resources per correctly solved task (subscription quota, input/output/thinking tokens, cache writes, context pressure, calls, latency, retries) without losing quality, safety or evidence. Measured numbers are labelled `[MEASURED]`, `[DERIVED]`, `[ESTIMATE]`, `[INFERRED]` or `[N/A]`.

## Principles applied

- Diagnose deterministically before optimizing. Every new capability is local, stdlib-only, read-only or advisory, except the Bash output filter, which is experimental and **off by default**.
- No proxy, no credential access, no command rewriting, no new dependency, no model call added by AAR.
- Tokens are not cost: a token cut that breaks prompt caching or causes re-reads can raise the bill (arXiv 2607.12161: tool-output compression −38.4% tokens, +6.8% billed API cost; external study, not measured here). Savings from different studies are never added up.

## What 1.1.0 adds

| Capability (prompt §) | Mechanism | Default | Status |
|---|---|---|---|
| Startup context audit (7.1) | `aar doctor context`: CLAUDE.md + imports, auto memory, plugin/user skill descriptions (real frontmatter parser, 1,536-char cap per skill), agents, commands, MCP server names, AAR's own share, measured startup prefix from the newest transcript, duplicate instructions, never-used plugins/skills/MCP in the last N days (diagnostic tool pruning), optional tools on PATH (rg, fd, ast-grep, ctags, jq, LSP plugins). Suggests `skillOverrides`, per-project `enabledPlugins`, `disable-model-invocation`; never applies them. | on demand | stable (read-only) |
| Cache doctor (7.6, 7.12) | `aar doctor cache`: per thread cache read/write by TTL bucket (5m/1h), hit ratio, thinking tokens, effort; rebuild events with inferred cause (compaction, model switch, idle > TTL, effort switch on a model that does not keep cache, unknown); subagent cold starts and reuse after TTL expiry; hedged recommendations (`subagentPromptCacheTtl`, `experimental.cacheTtl`). | on demand | stable (read-only), causes are `[INFERRED]` |
| Loop guard (7.9, 7.11) | Hook: identical call + identical result + no edit in between, N times (default 3) → one advisory per signature; duplicate `Read` of an unchanged file range → counter, advisory on the 2nd duplicate. Covers failing commands via `PostToolUseFailure`. Never blocks. | `advisory`, threshold 3 | advisory, verified for activation in one smoke (`docs/smoke-results.md`); no savings measured |
| Cache-cold notice (7.7) | `UserPromptSubmit`: if the last request is older than its own TTL bucket and the context is above `abs_tokens.monitor`, tells the orchestrator that this request already re-writes up to the estimated context (an upper bound: a prefix shared with other sessions may still be cached); if the old context is not needed for what follows, it recommends `/clear` or `/compact` so later turns carry less. | ACTIVE (estimate is an upper bound) | activation shown in smoke S4; token figure overstated in smoke S4 |
| Bash output filter (7.4, 7.5) | `PostToolUse` `updatedToolOutput` for Bash stdout only: lossless TOON or minified JSON when lossless (round-trip checked), else head/tail + every error/warning/path:line line, repeated lines collapsed; raw stdout saved locally (0600; purged opportunistically, see Retention below) and its path given to the model. stderr and exit fields untouched; unknown shape or any error → original output. | **off** | experimental; enable with `aar config set output_filter.enabled true` |
| Usage attribution (7.12) | `aar metrics` adds thinking tokens, effort per model, cache-write TTL split, loop/filter counters and last observed 5h/7d quota percentages (statusline input, subscribers only). | on | stable |
| Search, quality gates, cache-aware lifecycle (7.2, 7.11, 7.7) | Guidance in `policy-detail.md` (loaded on demand, zero startup cost). | — | guidance |

## rc.2: what acts on consumption, and with what status

rc.1 was mostly diagnostic. rc.2 adds levers that change what the agents do, each at the moment it matters, with no permanent context cost. Status vocabulary: ACTIVE (on by default), EXPERIMENTAL (opt-in or unproven), DISABLED (shipped off), DOCUMENTARY (guidance), REJECTED.

| Lever | Acts on | How | Status |
|---|---|---|---|
| Search coach | wide searches, whole-file reads, truncated pipelines | One advisory per pattern per session, only when the pattern happens: recursive grep without `-l/-c/-m`, `cat` of a file > 64 KB, unscoped `find /`, `Read` returning > 1,500 lines, Grep content output > 200 lines, large Bash search output, `… | head -n N` that returned exactly N lines from a search/test command without `pipefail`. Mentions ast-grep only if it really is ast-grep (`--version`), the LSP tool only if seen in the session. Never blocks or rewrites. | ADVISORY by default (verified for activation in one smoke; `search_coach.mode off` to disable). |
| Loop guard (+ Bash edit epoch) | repeated identical calls, re-reads | as in rc.1; Bash commands that write files now count as edits; heredoc bodies no longer parsed as redirects. | ADVISORY by default (verified for activation in one smoke; `loop_guard.mode off` to disable) |
| Reuse-vs-fresh advisory | re-writing a cold subagent cache | `SendMessage` to an agent idle longer than its TTL (5 min, or 1 h if its transcript shows it) with ≥ 30k context: says the resume re-writes ~K tokens and that a fresh agent with a compact brief may cost less. | ACTIVE (`reuse.cold_advisory`) |
| Git guard for concurrent owners | lost or captured work | A subagent's `git stash` / `reset --hard` / `checkout --` / `restore` / `clean -f` / `commit -a` is denied only while another `aar:implementer`/`aar:worker` is active in the session; message gives alternatives. Implementer/worker prompts carry the same rule. | ACTIVE (targeted deny) |
| Evidence pack | audit/review turns | `aar evidence --base REF --run CMD …`: commits, diffstat, budgeted diff with explicit omissions, exit code + tail of each validation command, referenced decisions/findings. The reviewer keeps Read/Grep/Glob for independent inspection. | ACTIVE (on demand) |
| Startup breakdown | startup prefix | `aar doctor context --startup`: per-component chars [MEASURED] / tokens [ESTIMATE] from the transcript's request shape and attachments, explicit unattributed remainder, ranked native levers. | ACTIVE (on demand) |
| Routing profiles | model/effort per role | `profile economy|balanced|precision` renders the policy's Models line; balanced is byte-identical to 1.0.1. The Agent tool accepts `model` and `effort`. | EXPERIMENTAL (default balanced) |
| Bash output filter | large Bash stdout | rc.1 filter + atomic raw writes, per-session raw cap (`output_filter.raw_max_mb`, default 50), purge at write time, concurrency-tested. Replacement on success was observed live in smoke S5 (`docs/smoke-1.2.md`; see also `docs/smoke-plan.md`; evidence by case in `docs/output-filter.md`). | DISABLED (not applied to failing commands: Claude Code sends them through PostToolUseFailure; smoke S1 did not show replacement) |
| Compact serialization | structured tool data | Minified JSON only. TOON/TSV/CSV evaluated offline (`docs/serialization.md`). | DISABLED (JSON minify runs only inside the disabled output filter) / TOON not enabled / CSV-TSV rejected |
| Learned micro-skills, judge-model loop detection, indexes/RepoMap, proxies | — | — | REJECTED or DEFER (see matrix) |

## 1.1.1 defaults: loop guard and search coach

`loop_guard.mode` and `search_coach.mode` default to `advisory` (verified for activation in one smoke each, `docs/smoke-results.md`; turn off with `aar config set loop_guard.mode off` / `aar config set search_coach.mode off`). No savings in tokens, cost or quota are claimed. Replay proxy of the 1.1.1 decision functions over 112 local sessions (84,282 tool calls; counts, not savings): the loop guard would fire 63 times (Bash 50: 31 with neither an edit nor a different result within 10 calls, 11 followed by a different result, 8 by an edit; Read 13) and the duplicate-read advisory 66 times; coach triggers (raw / sessions with at least one) grep_r 1,697 / 81, pipe_head 917 / 81, bash_big 777 / 70, find_root 24 / 14, cat_big 22 / 17, read_big 2 / 2, each at most once per session. Different-result and edit-followed cases are likely false positives or legitimate polling.

## Output filter: evidence and limits

Successful vs failing commands, Claude Code's own ~10 KB truncation, stderr handling and what the local transcript does and does not show are documented separately in [`output-filter.md`](output-filter.md). Short version: the filter is off; live replacement was never observed; failing commands go through `PostToolUseFailure` and are not filtered.

## Retention

Raw outputs (`AAR_HOME/raw`) and session state (`AAR_HOME/state`) are purged opportunistically: on every main-thread SessionStart (raw files older than `output_filter.raw_retention_days`, default 3) and, for raw files, also at write time in a running session; session state directories not modified for `retention_days` (default 14) only on a SessionStart with source `startup` (not resume, clear or compact). There is no guaranteed deletion after 3 or 14 days: if no session runs, the files stay. Delete `AAR_HOME` yourself if you need a guarantee.

## Measured on the author's installation (2026-12-06, sanitized)

Not efficiency evidence: these numbers describe one installation and one session.

**Startup prefix** (`aar doctor context --startup`, first request of this session; measured total 64,623 tokens). chars [MEASURED] / tokens [ESTIMATE chars/4]: eager tool schemas (22) 59,036 / 14,759 — of which the claude.ai artifacts connector's 7 tools 18,340 chars; skill listing 29,370 / 7,342; initial task prompt 29,743 / 7,435; agent listing 18,157 / 4,539; system prompt 12,999 / 3,249; SessionStart hook context 8,704 / 2,176; MCP instructions 8,288 / 2,072; deferred tool names 3,411 / 852; CLAUDE.md 1,639 / 409; session context 1,146 / 286. Sum of estimates 43,123; **unattributed 21,500** (tokenizer and wire format; not distributed). AAR's own share: policy 2,078 bytes + 1,087 description chars.

Largest levers on that installation (suggestions only; nothing was changed): disable the claude.ai artifacts connector in projects that do not publish pages (~4.6k tokens of tool schemas + part of the MCP instructions); per-project `enabledPlugins: false` for plugins unused in that project (claude-security ~2.1k, pr-review-toolkit ~1.7k, modern-web-guidance, antislop listing chars); `skillOverrides` for built-in/user skills not used (anthropic-skills ~2.4k). Built-in tool schemas (~10k) have no verified per-project lever.

**Cache** (`aar doctor cache`, this session): main thread TTL 1 h, hit ratio 0.97; subagents TTL 5 m, hit ratios 0.72–0.96; 0 rebuilds; 1 cold-start subagent.

**Offline replay over 104 local sessions** (`benchmarks/replay_loop_guard.py`, 83,849 tool calls): loop guard would fire 61 times (Bash: 29 with no edit or different result after it, 11 followed by a different result, 8 by an edit — the last two groups are likely false positives or legitimate polling); duplicate-read advisories 66 (2,157 unchanged re-reads); `policy-detail.md` read once in 5,317 Reads — on-demand guidance alone is inert, hence the coach. Coach triggers (raw calls / sessions with ≥ 1): grep_r 1,693 / 79, bash_big 806 / 71, pipe_head 913 / 80 (was 29,058 / 92 before narrowing to "returned exactly N lines"), find_root 23 / 13, cat_big 22 / 17, read_big 2 / 2. Each fires at most once per session.

**Audit cost** (rc.1 auditor, Opus high): 44 sequential requests, context growing to ~123k, 3.9M cumulative cache reads, 30 Grep + 22 Read because it had no diff and no shell; only 181 KB of tool results. The driver is turns × context, which the evidence pack targets.

## Incidents from the rc.1 session and their resolution

| Incident | Resolution |
|---|---|
| An implementer ran `git stash` in the shared worktree | Git guard (targeted deny while another owner is active) + prompt rule in implementer/worker. |
| Hand-backs of resumed agents not counted | `aar metrics` counts each hand-back (`handbacks`, `completion_notices`, `handback_chars`). An agent can hand back more than once per run, so both counts are shown. |
| Handoff canary FAIL on `**status: X**` | Decorated status lines accepted in the first 15 lines. |
| Bash edits not bumping the epoch; heredoc text read as a redirect | Fixed (write targets bump the epoch; heredoc bodies and quoted text ignored). Not handled: `$(...)` and backticks. |
| loop.json read/write per tool call | Loaded only for handled tools; measured 60–68 ms per hook invocation including interpreter start with a full file (20 agents × 200 signatures). |
| Internal transcript fields | Missing fields give N/A, never a crash (tests per field); listed in `docs/compatibility.md`. |
| Loop guard false positives | Measured by replay (above); advisory only, includes "if you are deliberately polling, ignore this". |
| policy-detail.md never read | Measured; the coach delivers the relevant rule at the moment it applies. |

## Technology decision matrix

Licences and mechanisms were checked on the repository pages on 2026-12-06; last-commit dates were mostly not visible and are not claimed.

| Technology | Licence | Mechanism | Decision | Why / fallback |
|---|---|---|---|---|
| Claude Code hooks (`updatedToolOutput`, `additionalContext`) | — | native | **ADOPT** | Native, documented; `updatedToolOutput` documented for Bash only, so Read/Grep are not filtered. |
| Prompt-cache settings (`promptCacheTtl`, `subagentPromptCacheTtl`, `experimental.cacheTtl`) | — | native | **ADOPT (advice only)** | AAR recommends them from measured rebuilds; `aar profile apply` can write `subagentPromptCacheTtl` to project-local settings only with explicit `--yes`. 1h writes cost more per token on API pricing; subscription effect not observable. |
| `skillOverrides`, `disable-model-invocation`, per-project `enabledPlugins` | — | native | **ADOPT (advice only)** | The doctor suggests; the user decides. Plugin skills are not covered by `skillOverrides`. |
| Native LSP tool via LSP plugins | — | native | **INTEGRATE (detect)** | Reported by the doctor when a plugin declares `lspServers`; preferred over any external indexer. |
| ripgrep, fd, git grep, ast-grep, ctags, jq | MIT/Unlicense, Apache/MIT, GPL (git), MIT, GPL (ctags), MIT | CLI | **INTEGRATE (detect + guidance)** | Detected with `shutil.which`; never installed or bundled. |
| ccusage | MIT | reads local logs | **INTEGRATE (complementary)** | Cross-period cost reporting; `aar metrics` stays the per-session/agent view. Note its daily anonymous ping (`DO_NOT_TRACK=1`). |
| TokenEconomizer (MIT) / arXiv 2610.22732 | MIT | "operational micro-skills", tool pruning, intervening in "unproductive failure loops" | **ADAPT** | Ideas taken deterministically: usage-based pruning *diagnostic* and a rule-based loop guard. Anything needing model calls (micro-skills generation, model-based loop detection) is **DEFER**: it adds model calls and risks contaminated memory; the 18.4–30.9% figures are the authors' own on their task set. |
| RTK | Apache-2.0 CLI; BUSL-1.1 engine/proxy | rewrites Bash commands, filters output | **REJECT (as dependency)** | Command rewriting conflicts with "no automatic rewriting"; independent studies show no total-cost gain (Quesma: −5%/+5% billed API cost, pass rate down 1–2 points; JetBrains excerpt: +7.6% median at low effort). The native-hook filter covers the useful part, off by default. |
| context-mode | Elastic-2.0 | MCP + SQLite FTS, denies large reads | **REJECT** | Non-OSI licence, executes host code, measures bytes not cost or quality. |
| headroom | Apache-2.0 | local API proxy | **REJECT** | Sits in the credential path; proxies are out of scope. |
| LLMLingua | MIT | lossy prompt compression with a small LM | **REJECT** | Needs ML deps; lossy on code/errors. |
| token-optimizer-mcp, compressmcp, toonify-mcp, toon-formatting-plugin | MIT | MCP/hooks rewriting output or settings | **REJECT** | Edit global settings, silent rewriting, `npx` supply chain, self-reported numbers. |
| TOON (spec 4.4) | MIT | compact serialization | **REJECT as default / DEFER** | Maintainer benchmarks show near-parity with compact JSON on mixed data and CSV-level on flat data; needs format explanation; arXiv 2605.29676 reports that a compact notation "reduces tokens by up to 27% with accuracy within 14pp of the JSON baseline" (best case / upper bound, not point results). AAR only does lossless JSON minification. |
| CSV/TSV projection of uniform JSON arrays | — | — | **DEFER** | Lossless only with typed round-trip; little evidence of net gain once the model must reconstruct. |
| Aider RepoMap | Apache-2.0 | tree-sitter tags + PageRank + token budget | **DEFER** | Needs tree-sitter grammars (non-stdlib); LSP + rg cover most lookups without a permanent index. |
| Serena | GPL-3.0 app (MIT SolidLSP) | LSP via MCP | **REJECT (bundle) / user option** | GPL, Python 3.13 + uv; overlaps native LSP. Users may install it themselves. |
| codebase-memory-mcp, toktoken, token-savior, repo-mapper, repo-map-skill | MIT, AGPL, MIT, Apache, MIT | indexes / MCP | **REJECT/DEFER** | Permanent indexes with unverified or withdrawn benchmarks (token-savior re-measure: billed API cost −45%, wall time +40%, n=8); AGPL for toktoken. |
| agrep, tgrep, agentgrep, agent-grep, file-search-skill | MIT (file-search: MIT code / CC-BY-SA content) | rg wrappers / trigram index | **REJECT** | Experimental (v0.0.1, 1 commit) or wrappers that add latency over rg (agentgrep 30.9 ms vs 8.2 ms in its own demo). Guidance reaches the same goal. |
| ast-grep agent-skill | unclear | skill | **REJECT** | Licence unclear; a skill would add startup description tokens; guidance mentions ast-grep when installed. |

## Interactions considered

- **Output filter × prompt caching**: the filter acts on *new* tool output before it enters history, so it never mutates the cached prefix. Hooks that inject text into the middle of history do (#87966); AAR never does that.
- **Output filter × debugging/security**: stderr, exit fields, error/warning and `path:line` lines are always kept; raw output is recoverable from a 0600 file; unknown formats are untouched. Still off by default because fewer tokens can mean more re-reads.
- **Tool pruning × caching**: disabling plugins or MCP servers changes the tool list and invalidates the cache *once*; with tool search (deferred tools) tool changes do not. Advice is given per project, to be applied between sessions.
- **Loop guard × legitimate retries**: only identical call + identical result + no edit between; advisory only; a polling loop that is expected costs one notice.
- **Compaction × cache**: compaction rebuilds the conversation layer; after an idle gap longer than the TTL the request that resumes the session pays the full re-write anyway; the cache-cold notice then suggests `/clear` or `/compact` so later turns carry less, instead of compacting earlier.
- **Worker reuse × cold cache**: subagents default to a 5-minute TTL; `SendMessage` after > 5 minutes pays a full re-write. The cache doctor measures this before anyone raises TTLs.
- **Caveman/Compact × Concise/Ponytail**: AAR keeps its report modes for subagents; it adds no new style instruction. Shorter visible output does not imply fewer thinking tokens (now measured separately).
- **Skills learned × startup context**: not implemented; any learned skill adds a description to every turn.
- **MCP servers × tool definitions**: counted by the doctor; with tool search on, their cost is deferred.
- **Quality gates × coverage**: guidance only; the loop guard flags reruns of the same failing test without edits, never skips a required gate.

## Go / no-go per capability

| Capability | Functional | Operational evidence | Default |
|---|---|---|---|
| doctor context / cache, metrics additions | GO (tests) | read-only, no risk | on demand |
| loop guard advisory | GO (tests) | activation verified in one smoke (S2, 1.1.1); risk limited to one notice per signature | **advisory** |
| search coach | GO (tests) | activation verified in one smoke (S3, 1.1.1) | **advisory** |
| cache-cold notice | GO (tests) | none yet | on |
| Bash output filter | GO (tests) | none; literature mixed-to-negative on total cost | **off** |
| micro-skills generation, model-based loop detection, TOON, RepoMap/indexes | — | — | not shipped |

## Known limitations / future work (observed, not addressed in 1.3.1)

- Resumed implementers kept growing: contexts of 300–366k tokens were observed.
- Cold-cache resumes (about 11 in one session) pay a cache rewrite; `aar doctor cache` reports them.
- `aar q` is barely used by subagents (8 calls against about 1.8k Bash/Grep calls in one session).
- Agent renewal by marginal cost (replace a long-lived agent instead of resuming it) is not implemented.
- API-equivalent cost is not subscription quota: only end-of-session rate-limit snapshots exist, so cost figures are list-price estimates.
