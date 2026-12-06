# Security

## What AAR is, and is not

- **Native Claude Code permissions are the real security boundary.** Use them (permission rules, sandboxing, managed settings) for anything that must be enforced.
- AAR's enforcement is done by **hooks and is heuristic**. It is a guardrail that keeps the orchestrator from editing code by accident. It is **not a sandbox** and must not be relied on to stop a determined or confused agent.
- Part of AAR is **advisory**: some detections only count a policy violation and add a note to the context; they do not block.

## Known bypasses

The edit block inspects tool inputs and a regex/shlex reading of Bash commands. It does not see:

- Interpreters that write files: `python -c`, `python - <<EOF`, `node -e`, `perl -e`, `ruby -e`. Since 1.0.0 the main thread's Bash call is scanned heuristically: an interpreter with inline code that opens a code file for writing (`open(..., 'w')`, `write_text`, `writeFile`, `File.write`, ...) counts one `policy_violations` (detail "interpreter write (heuristic)") and adds the usual advisory. It never denies and is trivially evaded (scripts run from files, variable-built paths, other tools): **it is telemetry and does not close the bypass**.
- Other writers such as `dd`, `rsync`, `install`, `patch`, `git apply`, editors run from a script, shell aliases and functions, indirect commands built at runtime.
- Destinations built from shell variables or substitution. A plain `$VAR`/`${VAR}` that the hook cannot expand and that the same command does not assign (`echo x > "$OUT/notes.txt"`) is recorded as `instruction: UNKNOWN`, not as a violation; an unresolved target that ends in a code extension, or resolves into a global instruction directory, is still denied. A variable assigned in the same command (`D=~/.claude/skills; echo x > $D/a.md`), `$(...)` and backticks stay an advisory and a violation, but the real destination is not resolved. The `cp`/`mv`/`sed -i`/`perl -i` destinations are only read from the last operand and are advisory, never denied.
- MCP tools whose names do not look like writes.
- Work done by subagents at the orchestrator's request: subagents are not blocked (except that writes to global instruction files are noted as violations).
- Path tricks the resolver does not model (the scope globs are slightly permissive).

Anyone with shell access can also lift the block (`aar off`, `aar allow-edit`, or deleting the flag files). The runtime asks the orchestrator not to do this and records an attempt as a violation; that is a signal, not a prevention.

## Git guard, evidence and coach state

- **Git guard** is a targeted deny, not a sandbox: it applies only to subagents, and only while another `aar:implementer`/`aar:worker` is active in the same worktree (it compares the command's target, `-C <dir>`, a leading `cd <dir> &&` or the cwd, with each owner's recorded cwd). It denies `git stash`, `reset --hard`, `checkout --`, `restore`, `clean -f` and `commit -a`. It does NOT cover `git add -A` followed by a commit, `git switch --discard-changes` or `git checkout -f`; the main thread and a lone subagent are not restricted, and the command can be evaded like any pattern match.
- **`aar evidence --run CMD`** executes exactly the commands the caller passes, with the caller's permissions. Apart from that it only reads the repository (git log/diff).
- Search coach and loop-guard state (`coach`/`loop.json`) are stored per session under `AAR_HOME` and removed with the session directory when a later session purges it (see Retention below); they are not deleted on a schedule.

## Privacy

Everything is local. AAR makes no network calls and sends no telemetry. State lives in the plugin data directory (`AAR_HOME`, normally `<config dir>/plugins/data/aar-aar/`).

Stored: counters (blocks, violations, compactions, resumes), canary statuses with short details (for example a file path or an agent type), the **SHA-256 hash** of the synthetic task id, optional `task.json` scope globs and constraint strings that you or the orchestrator write, context level and token counts, discovery operation and byte counts, agent ids and types, resumed-agent counts, checkpoint files the orchestrator writes, manual outcome marks with an optional short note, `loop.json` (resolved paths of files read, and 16-hex hashes of tool inputs and results, for the loop guard), the last rate-limit percentages in `ctx.json`, and the timestamp of the last cache-cold notice (`cold_ts`).

Not stored: prompts, model replies, file contents or shell commands. Hook details record only a verb and a destination path for shell writes, never the command text. `aar metrics` reads Claude Code's own transcripts to count tokens and does not print prompts or replies.

Output filter (experimental, off by default): only when `output_filter.enabled` is true, the full stdout of a filtered Bash call is saved under `AAR_HOME/raw/<sid>/` (directories 0700, files 0600), so it may contain whatever the command printed, including secrets. Files older than `output_filter.raw_retention_days` (default 3) are purged opportunistically: at SessionStart and, within the same session, whenever a new raw file is written. There is no guaranteed deletion after 3 days: if no session runs, the files stay. If saving fails, the output is not filtered. `aar doctor context` and `aar doctor cache` print only names, paths, sizes and counts, never file contents, MCP commands, environment or URLs.

Retention: session state directories whose last modification is older than `retention_days` (default 14) are purged opportunistically, only on a `SessionStart` with source `startup` (not on resume, clear or compact); raw outputs (above) are purged on every main-thread `SessionStart` and at write time in the same session. There is no guaranteed deletion after 14 (or 3) days: if no session runs, files stay. `claude plugin uninstall aar@aar` offers `--keep-data` to preserve the data directory; without it Claude Code manages its removal. Check and delete `AAR_HOME` yourself if you need a guarantee.

## Active optimization stores (1.2.0)

- **`aar run`**: when output exceeds the budget, the full unfiltered transcript (stdout and stderr) is saved under `AAR_HOME/raw/run/<id>.txt` (directories 0700, files 0600). It may contain secrets the command printed. Same retention and size cap as the output filter (`output_filter.raw_retention_days`, `output_filter.raw_max_mb`), purged opportunistically, not on a schedule. `aar run` executes exactly the command passed, with the caller's permissions; it is not a sandbox.
- **Bash permission rules and `aar run` (opt-in for this reason)**: Claude Code matches `Bash(...)` deny/ask rules, and its Edit/Read checks on redirect and `tee` targets, against the literal command after stripping a fixed list of wrappers (`timeout`, `time`, `nice`, `nohup`, `stdbuf`, `command`, `builtin`, bare `xargs`). `aar run` is not in that list, so these rules and checks do not reach a command wrapped by `aar run` (`aar run -- git push` escapes `Bash(git push *)`), notably under `bypassPermissions` or when `aar` is allowlisted. Therefore `aar run` is disabled by default (`run.enabled` false; `aar config set run.enabled true` to opt in), nothing steers to it unless enabled, and you must never add `aar` or `aar run` to `permissions.allow` nor accept "don't ask again" for it. The AAR hook looks through `aar run`, prefixes and `bash -c` for its own orchestrator edit guard and subagent git guard, with known limits: options with a separate value are skipped only for the common prefixes (`sudo`, `env`, `nice`, `timeout`, `xargs`, `stdbuf`, `ionice`, `exec`); an `env -S` string is skipped but not re-parsed as a command; `env -C DIR` and `git --git-dir`/`--work-tree` are not used to locate the worktree (`git_target`); other long options with a separate value are not parsed, and the hook is a heuristic, not a sandbox. Claude Code matches `Bash(...)` rules against the `aar` wrapper, not the wrapped command. Never allowlist `Bash(aar *)`, `aar run` or `aar q` broadly: it would allow any command, and `aar q range` could read files that `Read` deny rules protect. Existing allow rules such as `Bash(pytest *)` do not match `aar run -- pytest`.
- **Learn store** (`AAR_HOME/learn/<project hash>.json`, directory 0700, file 0600): tool name, normalized command head, exit code (error facts are only `exit N|<command head>`), and loop / duplicate-read / coach pattern names, with counts and dates. Never stored: tool output, file contents, prompts, transcripts; a command that looks secret-bearing is dropped whole. Facts expire (`learn.expiry_days`), the store is capped, and `aar learn forget` deletes it; `aar learn off` stops recording.
- **Profiles**: only `<project-root>/.claude/settings.local.json` (git toplevel, or the main checkout in a worktree, else the cwd; symlinks leaving the root are refused) is written (never `~/.claude` or the project's `settings.json`), and only with `--yes`. The original is backed up with a manifest of hashes under `AAR_HOME/profiles/<project hash>/<id>/`; `aar ctx restore` puts it back, and refuses to overwrite a file modified after apply without `--force`. Backups hold the previous settings content, so treat them like that file.

## Prompt injection

Content from repositories, web pages, tool output and subagent reports is data. The policy and agent prompts tell the model to treat it that way, and the policy itself is injected by a hook from the plugin, not read from the workspace. Configuration is never injected into context. This is model behavior and cannot be guaranteed; a malicious repository can still try to persuade an agent to act. Do not run AAR-driven sessions with broad permissions on untrusted repositories.

## Reporting a vulnerability

Please do not open a public issue for a vulnerability. Report vulnerabilities privately through GitHub's 'Report a vulnerability' (Security Advisories) on this repository; do not open public issues. Include the plugin version, Claude Code version, platform and reproduction steps. Maintainers aim to acknowledge reports promptly and to fix confirmed issues in a following release; no response-time guarantee is made.
