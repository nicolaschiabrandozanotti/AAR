# Install and operate

## Install

Primary route: a versioned release artifact (`adaptive-agent-runtime-<version>.tar.gz` plus `SHA256SUMS`, built by `scripts/build-release.sh`), installed with `scripts/install-from-artifact.sh`. It verifies the checksum, extracts into an immutable directory per version (`~/.local/share/aar/releases/<version>`, override with `--releases-dir` or `AAR_RELEASES_DIR`; an existing version is never overwritten), and registers that directory as the `aar` marketplace.

```
scripts/install-from-artifact.sh --tarball adaptive-agent-runtime-<version>.tar.gz            # prints the plan, changes nothing
scripts/install-from-artifact.sh --tarball adaptive-agent-runtime-<version>.tar.gz --apply    # does it
```

`SHA256SUMS` is read from the tarball's directory unless `--sums FILE` is given. The checksum protects against corruption and truncated downloads, **not against tampering**: `SHA256SUMS` ships next to the tarball, so anyone who can replace one can replace the other. For authenticity, get the checksum (or the tarball) from a channel you trust separately. The script runs `claude plugin marketplace add <release dir>` and `claude plugin install aar@aar` (default scope user, `--scope project|local` to change it) and honors `CLAUDE_CONFIG_DIR`. Restart Claude Code or start a new session so the hooks and agents load.

Manual equivalent, from an extracted artifact or a clone:

```
claude plugin marketplace add <path-to-extracted-dir>
claude plugin install aar@aar
```

`claude plugin marketplace add` also takes a GitHub repo (`nicolaschiabrandozanotti/AAR`), but that follows the repository head, not a pinned version; prefer the artifact.

### Verify

1. `claude plugin list` shows `aar@aar` enabled.
2. Run `aar doctor` (invocation: see the README, "Quick start"; after the first session: `python3 ~/.claude/plugins/data/aar-aar/bin/aar doctor`, where `aar-aar` is the data directory name, i.e. `<plugin>-<marketplace>`; before it, `python3 "$(ls -d ~/.claude/plugins/cache/aar/aar/* | tail -1)/runtime/aar.py" doctor`). Expect `OK` for Python, plugin enabled, plugin cache, writable data directory and valid config. `WARN` lines (statusline not wired, runtime off) are informational.
3. In a new session, the first prompt should add a `Task id: AAR-T-...` line to the context and the `aar:*` agents should be available.
4. Optional: `bash tests/install_isolated.sh` from a clone runs a full install/disable/enable/uninstall cycle in a temporary config directory without calling any model. `bash tests/install_artifact_isolated.sh` does the same for install, upgrade and rollback from versioned artifacts.

## Upgrade

For marketplace installs that follow HEAD, use `claude plugin marketplace update aar` followed by `claude plugin update aar@aar`. For pinned releases use the artifact procedure below.

Extract and switch to the new version; the old release directory stays next to it, so rollback is a switch, not a rebuild:

```
scripts/install-from-artifact.sh --tarball adaptive-agent-runtime-<new>.tar.gz --apply
```

The script uninstalls `aar@aar` with `--keep-data`, removes the `aar` marketplace, adds the new release directory as the `aar` marketplace and installs again. User configuration and state live in the data directory and are kept. Restart to apply.

### Upgrade from 1.0.1

Same commands as above. The data directory and `config.json` are kept; the new keys (`loop_guard`, `cache`, `output_filter`) have defaults and old state files stay readable. To turn the new notices off:

```
aar config set loop_guard.mode off
aar config set cache.cold_notice false
```

The output filter is off unless you enable it. To roll back, switch to the 1.0.1 release (see below); the extra counters written by 1.1.0 are ignored by 1.0.1.

## Disable and enable

```
claude plugin disable aar@aar
claude plugin enable aar@aar
```

Without removing the plugin you can also run `aar off` (hooks exit immediately) and `aar on`.

## Uninstall

```
claude plugin uninstall aar@aar                  # default scope: user
claude plugin uninstall aar@aar --keep-data      # preserve the plugin data directory
```

Without `--keep-data` the data directory (`AAR_HOME`, normally `~/.claude/plugins/data/aar-aar/`) is not preserved. If you installed the statusline, run `aar statusline uninstall` first to restore your previous `statusLine`; otherwise `settings.json` keeps pointing at the shim in the data directory. A backup of `settings.json` (`settings.json.aar-backup-<ts>`) and the previous statusLine (`aar-statusline-previous.json`) are kept next to `settings.json`, so they survive an uninstall without `--keep-data`. To remove the marketplace: `claude plugin marketplace remove aar`.

## Roll back to a previous version

Rollback is the same operation as upgrade, pointed at an older release directory:

```
scripts/install-from-artifact.sh --switch <old-version>                                   # release already extracted: plan only
scripts/install-from-artifact.sh --switch <old-version> --apply
scripts/install-from-artifact.sh --tarball adaptive-agent-runtime-<old-version>.tar.gz --apply   # not extracted yet
```

The data directory is kept (`--keep-data` semantics) and counters written by a newer version are ignored by an older one. `tests/install_artifact_isolated.sh` exercises install, upgrade and rollback in a throwaway config directory and asserts the installed version and `installPath` from `installed_plugins.json` each time.

Secondary option, from a clone pinned to a tag (only when you have no artifact):

```
git clone https://github.com/nicolaschiabrandozanotti/AAR && cd AAR
git checkout <tag>
claude plugin uninstall aar@aar --keep-data
claude plugin marketplace remove aar
claude plugin marketplace add "$PWD"
claude plugin install aar@aar
```

`git reset --hard` is **not** a rollback mechanism: it rewrites a working tree, can destroy uncommitted work, and does not change what Claude Code has installed. A version switch is always "point the marketplace at another release directory and reinstall".

## Migrating from an earlier ad hoc runtime

If you previously ran similar orchestration through hand-written hooks, global agent files or a custom `CLAUDE.md` section:

1. Disable or remove the old hooks and any statusline that reads the old state, so two policies do not compete.
2. Remove duplicated agent definitions with the same role names from `<config dir>/agents`; the plugin's agents are namespaced `aar:*`.
3. Install AAR as above and run `aar doctor`.
4. Move any custom budgets or thresholds into `aar config set`. State files from the old runtime are not read.

## Building a release

`scripts/build-release.sh [REF]` (default `HEAD`; commit first, it archives committed files only) writes `dist/<version>/adaptive-agent-runtime-<version>.tar.gz` (a `git archive`, excluding `benchmarks/results`), `dist/<version>/SHA256SUMS` and `dist/<version>/RELEASE_NOTES.md` (taken from CHANGELOG.md), one folder per version so an older artifact is never overwritten. `dist/` is git-ignored; regenerate it any time with the same command. `OUT_DIR=/abs/dir` writes the version folder elsewhere (default `dist/`). Install the result with `scripts/install-from-artifact.sh` (above).
