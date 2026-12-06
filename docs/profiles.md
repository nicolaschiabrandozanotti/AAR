# Context, cache and model profiles (1.2, project-local, reversible)

All writes go to `<project-root>/.claude/settings.local.json` only (project root = git toplevel; in a git worktree the main checkout's root, as Claude Code reads it since 2.1.211; the plain cwd outside git; refused if the path resolves outside the root through a symlink; a warning is printed when git does not ignore it) (never `~/.claude/settings.json` nor the project's `.claude/settings.json`). Backups and manifests: `AAR_HOME/profiles/<project-hash>/<id>/`.

| Command | Effect |
|---|---|
| `aar ctx inventory [--json] [--days N]` | plugins, skills (source user/project/plugin/builtin), agents, MCP servers, claude.ai connectors; description chars and tokens (ESTIMATE, chars/4); usage in the project's transcripts |
| `aar ctx plan [--days N] [--allow NAME...] [--keep NAME...] [-o FILE]` | JSON plan: `{key, value, reason, evidence, risk}`; nothing is written |
| `aar ctx apply PLAN [--yes]` | default: dry run with unified diff. `--yes`: backup, atomic write, manifest (`before_sha`, `after_sha`, plan). Refuses if the file changed since the plan or is not a JSON object |
| `aar ctx validate [--plan FILE]` | re-reads user + project + local settings (read-only); planned keys effective?; static loaded counts before/after |
| `aar ctx restore [--id ID] [--force]` | byte-identical restore (deletes the file if it did not exist); refuses if modified after apply unless `--force`; idempotent |
| `aar profile apply economy\|balanced\|precision [--yes]` | writes `model`, `effortLevel`, `subagentPromptCacheTtl` from `defaults.json` `profiles` (`profile apply balanced` writes nothing and does not undo economy: use `aar ctx restore`). Same backup/restore. Unrelated to the `profile` config key that renders the policy Models line |
| `aar launch NAME [--print\|--exec]` | prints (default) or execs `claude --model .. --effort ..` |

Proposed keys (valid in project `settings.local.json`): `enabledPlugins` (only `false`), `skillOverrides` (`name-only`, user/project skills only; plugin skills are controlled via `enabledPlugins`), `disableClaudeAiConnectors`. `apply` also accepts `env.ENABLE_TOOL_SEARCH`, `promptCacheTtl`, `subagentPromptCacheTtl`, `model`, `effortLevel`, `autoMemoryEnabled`; any other key in a plan is refused.

Protected unless named in `--allow`: security plugins/skills (name contains `security`), aar itself, plugins/skills used in the window, plugins with hooks or MCP (usage not observable), plugins not found in `installed_plugins.json`, and everything when the window has fewer than 5 transcripts. `--keep` always wins. Connectors are disabled only if none of their tools appear in the window.

The main session model cannot be changed by a plugin at runtime: `model`/`effortLevel` take effect when Claude Code starts in the project (or via `aar launch`).
