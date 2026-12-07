# Compatibility

| Platform | Status | Notes |
|---|---|---|
| Linux | Tested | Unit tests and the isolated install test (`tests/install_isolated.sh`) pass on Debian 13 with Claude Code 2.1.337 and the system Python 3.13. Validated live on Linux with 2.1.337: plugin load, hooks, SubagentStart/SubagentStop, SendMessage and PostCompact. |
| macOS | Experimental | The code uses portable standard-library calls (`fcntl`, `os.replace`). Not tested. |
| Windows (native) | Experimental | A `msvcrt` locking backend, an exclusive-lockfile fallback and retrying atomic replace are implemented, and Git Bash is expected to run the hook command. Not tested. |
| WSL | Experimental | Should behave as Linux. Not tested. |

"Experimental" means the code is written for the platform but no one has run it there. Reports are welcome.

## Versions

- **Claude Code:** minimum and only tested version is 2.1.337, declared in `plugin.json` as `engines.claude-code >= 2.1.337`. Newer versions are untested. `aar doctor` warns if `claude` is not on `PATH`.
- **Python:** >= 3.9, standard library only, as `python3` or `python` on `PATH`. Both test suites pass with Python 3.13 (system) and 3.12.16; the tests start the hooks with the interpreter running them. 3.9 to 3.11 are only checked by parsing every runtime file with `feature_version=(3, 9)` (`tests/test_portability.py`); they were never run.
- **Shell:** the hook command is a shell one-liner (`command -v python3 || command -v python`, then run the script), so a POSIX-style shell must be available to Claude Code.

- **`/aar:aar-status`:** its `allowed-tools` entry uses `${CLAUDE_PLUGIN_ROOT}`. In Claude Code 2.1.337 the plugin command loader substitutes `${CLAUDE_PLUGIN_ROOT}` in each `allowed-tools` entry before building the permission rule (checked by reading the 2.1.337 loader, not by a live run). If a version did not substitute it, the rule would not match and Claude Code would ask for permission: it fails closed. The command calls `python3`; where only `python` exists, run `python <AAR_HOME>/bin/aar status` instead.

## Hook output and transcript fields (1.1.0)

- `hookSpecificOutput.updatedToolOutput` (used only by the experimental Bash output filter) is documented for Bash; AAR does not use it for Read, Grep or other tools.
- The following are internal transcript fields, not a documented interface; they were observed on 2.1.337 and may change. AAR never fails when one is absent; this is what each consumer does instead.

| Field | Used by | Fallback when absent |
|---|---|---|
| `promptCacheRequested` | cold-cache notice, reuse advisory (TTL choice) | TTL 5 min is assumed |
| `effort`, `perTurnEffort` (assistant entries) | `aar doctor cache` (effort-change cause), `aar metrics` | `N/A`; the effort-change cause is never inferred |
| `message.usage.cache_creation.ephemeral_5m_input_tokens` / `ephemeral_1h_input_tokens` | cache write split in `aar doctor cache` and `aar metrics` | `5m`/`1h` shown as `N/A` in `aar metrics`; `aar doctor cache` counts the whole write as 5m |
| `message.usage.output_tokens_details.thinking_tokens` | thinking tokens in `aar metrics` and `aar doctor cache` | `N/A` in `aar metrics` (never shown as 0) |
| `api-request-shape` (`shape.system`, `shape.tools`) | `aar doctor context --startup` | falls back to `attachment` `prompt_snapshot.systemPrompt` for the system prompt; tool schemas shown as `N/A` |
| `attachment` types `skill_listing`, `agent_listing_delta`, `mcp_instructions_delta`, `deferred_tools_delta`, `hook_additional_context`, `instructions`, `session_context` | `aar doctor context --startup` | that component is `N/A`; the unattributed remainder grows |
| `SubagentHandback` tool calls in `subagents/agent-*.jsonl`, `<task-notification>` queued commands in the main transcript | hand-back counts in `aar metrics` | counts are 0 |

## Data location

`AAR_HOME` is resolved as `$AAR_HOME`, then `$CLAUDE_PLUGIN_DATA`, then an existing `<config dir>/plugins/data/aar-*` directory, then `<config dir>/aar-data`. `<config dir>` is `$CLAUDE_CONFIG_DIR` or `~/.claude`.

## git

Session resolution maps worktrees to the main checkout with `git rev-parse --path-format=absolute --git-common-dir` (git >= 2.31); older git falls back to the same call without the flag (relative result joined with the cwd), and any failure keeps the cwd.
