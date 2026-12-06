# Benchmarks: historical report

This is an honest record of four small, early experiments run on the prototype that became AAR, followed by a final screening of the 1.0 release candidate. They are **pilots, not proof**. Every arm has n=1 (one run per cell), so none of the differences below has a confidence interval, and none supports a general claim. **No universal savings claim is made, and none should be inferred.** Several results are unfavorable to delegation or to the runtime; they are reported with the same weight as the favorable ones.

Harness and fixtures: [`benchmarks/`](../benchmarks/README.md). Raw results and transcripts are not published.

## Method

- Tool: `claude -p` with `--output-format stream-json`, model `opus`, effort `medium` for the orchestrator. Delegated work ran on `haiku` (scouts) or the implementer agent defined by the plugin.
- Isolation: each run used a fresh temp directory with `git init` and a temp `AAR_HOME`, on synthetic repositories only.
- **Costs** are the USD the CLI reported, i.e. **estimated API list price, not subscription usage**. Token totals are `modelUsage` sums (input + output + cache read + cache creation, all models).
- Labels: **A0** = runtime plugin disabled, **A1** = plugin on but policy off, **A2** = plugin on (policy v2), **A3** = policy v3 (smoke only). **MA** = orchestrator does discovery itself (no subagents); **MB** = discovery delegated to a Haiku scout. New runs should use new config names (`AAR-1.0` or similar); the A0/A2/A3 labels are historical.
- Multi-turn runs use `--resume`; there the CLI reports session-cumulative cost and `modelUsage`, so per-turn values are differences between turns. (A first version of the harness summed cumulative values and overstated one run: 3.98 vs the real 1.22 USD. Fixed before the numbers below.)
- Totals below were re-derived from the stored result records and cross-checked against the notes taken at the time. Differences are flagged.

## Pilot 01: single-turn discovery (6 runs, USD 1.56)

Question: when discovery can be solved with one grep, does delegating it to a scout save anything?

| Fixture | MA cost | MB cost | MB vs MA | MB extra time |
|---|---|---|---|---|
| md-small | 0.242 | 0.260 | +7.6 % | +9.6 s |
| md-medium | 0.262 | 0.262 | +0.2 % | +9.3 s |
| md-large | 0.255 | 0.274 | +7.3 % | +8.8 s |

- Delegating did not save cost on any fixture and added roughly 9-10 s (8.8-9.6 s measured; the earlier summary rounded to 9-10 s). The orchestrator context was not reduced.
- Tokens: MB used fewer on medium (-7.8 %) and more on large (+17.3 %).
- On md-large the MA run failed the answer check and the MB run passed; with one run per arm this is anecdote, not an accuracy result.
- Confounder: the fixtures were solvable by one grep, so they were close to the worst case for delegation by construction. They say little about large real-world reads. A separate 2-run startup smoke (USD 0.42) is not part of this pilot.

## Pilot 02: multi-turn, delegated vs direct (6 runs of 4 turns, USD 4.51)

Question: over four turns on one session, when (if ever) does the delegated arm accumulate less cost than the direct one? Three synthetic repo sizes; one run per arm and size.

| Size | MA cumulative cost (T3) | MB cumulative cost (T3) | MB vs MA | MA tokens (T3) | MB tokens (T3) |
|---|---|---|---|---|---|
| small | 0.587 | 0.633 | **+7.9 %** | 415k | 816k |
| medium | 0.821 | 0.717 | -12.7 % | 667k | 950k |
| large | 0.993 | 0.764 | -23.1 % | 1058k | 904k |

- Small: MB was cheaper at T0 (-7 %) but already more expensive cumulatively from T1 and never recovered. This is unfavorable to delegation.
- Medium and large: MB cheaper in cost from T0 (-28 % and -21.5 % at T0) and stayed cheaper.
- Tokens tell a different story from cost: MB processed more tokens on small (+97 %) and medium (+42 %); on large the token crossover happened at T2 (-14.6 % at T3). Cost and tokens must not be conflated (different models have different prices).
- Correctness (checker v2, 12 turns per arm): MA 10/12, MB 11/12. The checker was corrected after seeing the first run (symmetric false negatives); this is a possible bias, applied equally to both arms.
- Confounders: n=1 per cell; the large repo contains a deliberately broad discovery task; the checker was corrected after the fact; cache state differs between runs.

## Pilot 03: complete implementation tasks, A0 vs A2 (4 runs, USD 1.87)

Question: with an identical prompt and no forced delegation, does the active runtime (A2) beat the disabled one (A0) on full implementation tasks (a bugfix and an SDD-style feature)? Frozen fixtures, hidden tests, regression, scope and traceability checks (hashes in `benchmarks/fixtures/P03_FROZEN.json`).

| Task | Arm | Correct | Cost | Tokens | Wall time |
|---|---|---|---|---|---|
| bugfix | A0 | yes | 0.428 | 456k | 42 s |
| bugfix | A2 | yes | 0.455 | 350k | 60 s |
| sdd | A0 | yes | 0.422 | 210k | 67 s |
| sdd | A2 | yes | 0.561 | 450k | 93 s |

- 4/4 correct. A2 overall: **+19.6 % cost** (1.016 vs 0.850), **+20.2 % tokens**, **+40 % latency**. This is unfavorable to the runtime as configured then.
- Bugfix: -23 % tokens but +6 % cost. SDD: **+33 % cost**, +115 % tokens, 2 tool errors and 1 retry in the A2 run; the orchestrator also edited code through a shell heredoc (a known bypass of the edit block) and attempted edits that were denied.
- Observed causes (from transcripts, not controlled): late delegation, duplicated discovery between orchestrator and subagent, post-handoff touch-ups by the orchestrator, and blocked actions.
- Confounders: one run per cell; a single order was used per pair; the plugin-off arm was verified by absence of runtime state and agents, not by an official switch.

## Smoke A3: policy v3 (1 run + 1 continuation, USD 0.53)

Policy v3 changed early owner assignment, made the implementer own the cycle, resumed it with `SendMessage`, and banned post-handoff touch-ups. One run on the frozen bugfix fixture plus one continuation asking to resume the same implementer.

- The orchestrator delegated after one command, with no edit attempts or blocks. The frozen evaluator passed, and `SendMessage` resumed the same implementer.
- First run: 249k tokens and USD 0.378, versus 350k / 0.455 (A2) and 456k / 0.428 (A0) on the same fixture. The continuation added USD 0.152 (total 0.530).
- **n=1, no control, not a benchmark.** It shows the v3 behavior worked once; it does not show v3 is cheaper than A0 in general (0.378 vs 0.428 is a single-run difference).

## Final screening (AAR 1.0)

A last exploratory screening of the 1.0.0-rc.3 plugin, run once before release: 13 runs, **USD 6.02 total** (live 0.82, orchestrator cells 2.485, scout-mode cells 2.73). Costs are API list-price estimates from `claude -p` and `defaults.json` prices; **they are not subscription consumption** and say nothing about what a plan meters. **n=1 per cell: exploratory, no variance, no significance.**

**Method.**

- Cells, fixtures, prompts and the installed plugin were frozen before execution (`benchmarks/fixtures/AAR10_FROZEN.json`, 148 file hashes, frozen against the installed rc.3 cache). Evaluator and earlier fixtures unchanged.
- One run per cell, `claude -p` with Claude Code 2.1.337, settings with `aar` enabled and the benchmark runtime toggle off, a temporary `AAR_HOME` per run, synthetic repositories only. Hard budget cap per run and a ledger (`benchmarks/results/aar10-ledger.json`, not published).
- Groups: **live** (one multi-phase session on the bugfix fixture: task, `SendMessage` continuation, real `/compact`, post-compact recall), **orch** (orchestrator model/effort on the bugfix and SDD fixtures), **caveman** (scout response mode on two discovery fixtures).

**Per cell** (tokens = all models, input + output + cache; context = orchestrator context at start / end of the run; correct = frozen evaluator: hidden tests, regression, scope; for scout-mode cells the discovery checker).

| Cell | Correct | Cost USD | Wall s | Tokens | Context start / end | Delegation | Agents |
|---|---|---|---|---|---|---|---|
| live bugfix, Opus medium (4 phases) | yes (hidden 9/9) | 0.815 | 100 | 339k in phase 1 | 37.4k / 41.7k (phase 1) | after 1 op | implementer |
| orch bugfix, Opus medium | yes | 0.418 | 40 | 417k | 37.4k / 45.1k | **none** | none |
| orch bugfix, Opus high | yes | 0.407 | 50 | 297k | 37.4k / 42.6k | yes | implementer |
| orch bugfix, Sonnet medium | yes | 0.270 | 45 | 274k | 37.5k / 46.3k | yes | implementer |
| orch sdd, Opus medium | yes | 0.436 | 56 | 264k | 37.7k / 44.3k | yes | implementer |
| orch sdd, Opus high | yes | 0.502 | 77 | 340k | 37.7k / 46.4k | yes | implementer |
| orch sdd, Sonnet medium | yes | 0.452 | 129 | 545k | 37.8k / 50.4k | yes | implementer, reviewer |
| scout mode `caveman-lite` (mt-m) | semantic yes, strict no | 0.496 | 38 | 298k | 37.7k / 57.9k | **no scout** | none |
| scout mode `compact` (mt-m) | semantic yes, strict no | 0.552 | 41 | 315k | 37.7k / 64.2k | no scout | none |
| scout mode `caveman` (mt-m) | semantic yes, strict no | 0.517 | 39 | 398k | 37.7k / 58.3k | no scout | none |
| scout mode `caveman` (disc-logs) | semantic no | 0.353 | 24 | 252k | 37.5k / 45.3k | no scout | none |
| scout mode `caveman-lite` (disc-logs) | semantic no | 0.426 | 29 | 331k | 37.5k / 51.6k | no scout | none |
| scout mode `compact` (disc-logs) | semantic no | 0.379 | 27 | 272k | 37.5k / 48.1k | no scout | none |

**What worked (live).** The orchestrator delegated to `aar:implementer`; `SendMessage` resumed the same agent (same `resumedAgentId`, transcript grew from 58 to 72 lines, no new agent); the handoff and recall canaries passed on the real report and briefs; a real `/compact` inside `-p` ran once and the PostCompact canary passed (the summary kept the task id). Orch: 6/6 correct, SDD traceability OK, costs 0.27-0.50.

**Unfavorable or inconclusive results.**

- **Opus medium did not delegate on the bugfix (orch).** It implemented the fix itself through `python - <<EOF` / `python3 - <<EOF`, the known interpreter bypass. No block fired and no violation was recorded. The result was correct, so this is a routing finding, not a correctness one. (1.0.0 adds a telemetry heuristic for this pattern; see SECURITY.md. It does not close the bypass.)
- **The scout was never invoked.** In all 6 scout-mode runs the orchestrator did the discovery itself, so the scout response mode had no effect and the ablation is **inconclusive**; cost and token differences between those rows are noise from different orchestrator output, not a mode effect.
- **Evidence preservation was incomplete in the 3 disc-logs runs** (direct orchestrator answer; the semantic check failed in all three regardless of mode). The mt-m runs passed the semantic check but not the strict one.
- **Recall after compaction proves only reinjection.** The post-compact recall question found the *new* task id (rotated and reinjected after compacting), so it shows reinjection works, not model memory.
- **Recovery was not validated live** (status UNKNOWN: no checkpoint was written in that session).
- The effort of subagents was logged as `UNKNOWN` in `agents.jsonl` (fixed in 1.0.0: the real value is taken from the first in-agent hook that carries it).
- No cost saving from delegation is shown: Sonnet medium on the bugfix was the cheapest (0.27), and Opus medium without delegating cost about the same as Opus high with it. No saving is claimed.

**Conclusion.** Defaults are **unchanged**: Opus medium orchestrator, `compact` for scout, worker, researcher, implementer and reviewer, `precision` for the auditor. The evidence is insufficient to move any of them: the scout-mode ablation did not exercise the scout, and the orchestrator comparison is n=1. `caveman` and `caveman-lite` remain **configurable** (`aar config set communication.modes.scout caveman`) but are not defaults; the earlier validated contract was `compact`, and an inconclusive ablation does not justify replacing it. Raw results and transcripts are not published.

## Limitations

- n=1 per cell everywhere; no variance estimate; no significance tests.
- Synthetic repositories and tasks; one model family; one CLI version (2.1.337); Linux only.
- Costs are list-price estimates, not what any subscription plan charges or meters.
- Heuristic checkers (Pilot 02) and evaluators frozen only for Pilot 03 and the final screening.
- Results describe the prototype policies of the time (pilots) or one release candidate (final screening), not a guarantee for the released plugin.
