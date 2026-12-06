# Troubleshooting

Start with `aar doctor` (invocation in the README). It checks Python, the Claude Code version, plugin enablement, cache, data directory writability, config validity, statusline wiring and the OFF flag. `aar status` prints the data directory, the OFF flag, edit overrides and session count.

| Symptom | Likely cause and fix |
|---|---|
| Nothing happens, no policy in context | Plugin disabled or not loaded (restart Claude Code); `aar off` is set (run `aar on`); `AAR_OFF=1`; Python not on `PATH` (hooks fail open silently). The policy is injected only on `startup` and `clear`, not on `resume`. |
| CLI not found | `aar.py` lives in the plugin cache: `~/.claude/plugins/cache/aar/aar/<version>/runtime/aar.py`. Check the path for your `CLAUDE_CONFIG_DIR`. |
| Edits denied: "el orquestador no edita código" | Expected: the main thread must delegate. If you really want inline edits, run `aar allow-edit` (2 h), or `aar allow-edit <session id> --ttl MIN` for one session. `aar deny-edit` revokes it. |
| Edit to a skills/agents file denied | Global instructions need a per-session override: `aar allow-edit <session id>`. |
| `aar status` shows `cache=MISSING` | The plugin cache is absent; reinstall with `claude plugin install aar@aar`. |
| `enabled=unknown` | `aar@aar` has no entry in `settings.json` (for example installed with another scope or a different config dir). |
| Statusline shows `CTX N/A` | Claude Code did not send context data for that session. |
| Statusline `DEGRADED` | Instruction or compaction canary FAIL, or two consecutive handoff FAILs. A signal to check, not proof of context rot. |
| `CANARY FAIL` notice | The named check failed. Inspect the detail, verify the task state, consider a checkpoint and `/compact` or a fresh session. A FAIL does not prove degradation and a PASS does not prove health. |
| Statusline not shown | Run `aar statusline install --apply`. If one exists, add `--wrap`. Restart Claude Code. |
| `aar config validate` reports errors | Fix or delete the offending keys in `AAR_HOME/config.json`; invalid values are ignored meanwhile. `config set` refuses to write if `config.json` is unreadable. |
| `aar metrics` prints `sin sesiones` | No transcripts found under `<config dir>/projects` (or `AAR_PROJECTS`) for the selected period. |
| Costs look wrong | They are estimated API list prices from `defaults.json`, not your subscription usage; override prices in config if they changed. |
| A hook seems slow or state is not written | The per-session lock timed out (1 s) and the hook skipped state writes by design. Check for stuck processes and disk problems. |

Cleaning up: state directories are in `AAR_HOME/state/<session id>/`; deleting one is safe. Deleting `AAR_HOME/config.json` restores defaults.
