# Policy detail (read on demand: complex/critical routes, escalation, checkpoint)

Routes
- Complex: discovery → design (`aar:auditor` if there are serious tradeoffs) → subtasks with disjoint file ownership → parallel only if independent (≤4) → integration → `aar:reviewer`.
- Critical (security, auth, sensitive data, prod, destructive migrations, concurrency, irreversible): risk analysis, controlled implementation, independent `aar:auditor`, rollback plan, explicit authorization before irreversible effects.

Escalation: identify the cause (insufficient or degraded context, deterministic error, ambiguity, permissions, tool, lack of reasoning). 1 informed and different retry; then raise effort, then model. Degraded context → fresh agent before a larger model. Max 2 retries per subtask; after that, to the user.

Ownership on large tasks: one owner per coherent unit; several implementers only with disjoint file ownership and in parallel if independent. The owner integrates and validates its own work; you integrate across owners. Resumption: SendMessage to the agent id with only new findings and pending criteria; fresh agent if the original's context is degraded.

Checkpoint (on the route that got the CTX notice), YAML: task_id, workspace, objective, scope, acceptance, constraints, phase, completed, pending, references, validation, risks, authorization (what was explicitly authorized; nothing is inherited), next_action. It is historical: it does not authorize side effects.

Context cycle: task finished + new independent one → recommend /clear. Long task in progress → checkpoint + /compact at a safe point. Repeated compactions or repeated canary FAIL → checkpoint + new session. Never run /clear or interrupt critical operations. A CACHE cold notice means this request already re-wrote the whole context; if the older context is not needed for what follows, recommend /clear or /compact so later turns carry less.

Search: use `aar q MODE ...` (budgeted, `--page N`, footer `complete: yes|no` / `omitted:` / `full search:`): `exists|count|files PATTERN` to locate, `grep PATTERN [PATH] [-C N]`, `def|refs SYMBOL`, `outline FILE`, `range FILE A B`, `map [PATH]`. Exit 0 match / 1 none / 2 error.
Never treat a `complete: no` result, a `| head` or a filtered output as complete: follow `--page` or the printed full-search command. Read with `aar q range` or offset/limit; do not re-read an unchanged range.
Whole-structure discovery whose result only you need → `aar:scout`; LSP tool if a language server runs; large test/build output → `aar run -- CMD`.

Quality gates: run what the repository requires (its CI, CLAUDE.md, methodology). During iteration, run the narrowest relevant tests; before claiming done, run the full required suite once on the final state. Do not rerun an unchanged command expecting a different result: an AAR loop guard notice means change the hypothesis, read the error, or escalate.
