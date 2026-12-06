#!/usr/bin/env bash
# Build dist/<version>/adaptive-agent-runtime-<version>.tar.gz (git archive of REF, default HEAD), dist/<version>/SHA256SUMS
# and dist/<version>/RELEASE_NOTES.md. Each version gets its own folder, so an older artifact is never overwritten. Usage: [OUT_DIR=/abs/dir] scripts/build-release.sh [REF] (OUT_DIR default: dist inside the repo). Needs git, gzip, sha256sum, python3. No network.
# Reproducible: tar mtimes come from the commit; gzip -n omits the name/time. results/ is never tracked, and is
# excluded explicitly as well.
set -euo pipefail
P="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$P"
REF="${1:-HEAD}"
V=$(git show "$REF:plugin/.claude-plugin/plugin.json" | python3 -c 'import json,sys; print(json.load(sys.stdin)["version"])')
N="adaptive-agent-runtime-$V"
D="${OUT_DIR:-dist}/$V"; mkdir -p "$D"
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
git archive --format=tar --prefix="$N/" "$REF" -- . ':(exclude)benchmarks/results' > "$T/a.tar"
# Abort if the archived tree carries a local path (no test uses one as synthetic data).
if tar -xOf "$T/a.tar" | grep -aqE '/hom[e]/|/User[s]/'; then echo "error: archive contains a local home path" >&2; exit 1; fi
gzip -n -9 < "$T/a.tar" > "$D/$N.tar.gz"
(cd "$D" && sha256sum "$N.tar.gz" > SHA256SUMS)
python3 - "$V" "$REF" > "$D/RELEASE_NOTES.md" <<'PY'
import re, subprocess, sys
v, ref = sys.argv[1:3]
log = subprocess.run(["git", "show", f"{ref}:CHANGELOG.md"], capture_output=True, text=True, check=True).stdout
m = re.search(r"^## \[%s\][^\n]*\n(.*?)(?=^## \[)" % re.escape(v), log, re.S | re.M)
print(f"# Adaptive Agent Runtime {v}\n")
print(m.group(1).strip() if m else "See CHANGELOG.md.")
print("\n## Install\n\n```\nclaude plugin marketplace add <path-to-extracted-dir>\nclaude plugin install aar@aar\n```\n")
print("Verify the archive with `sha256sum -c SHA256SUMS`. Requires Claude Code >= 2.1.337 and Python >= 3.9.")
PY
echo "built $D/$N.tar.gz"; cat "$D/SHA256SUMS"
