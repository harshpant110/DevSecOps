#!/usr/bin/env bash
# scripts/rollback.sh [version]   run an earlier version again. Default: the one before the current.
# The database is not touched. Migrations must therefore stay compatible with the previous version.
set -euo pipefail
. "$(dirname "$0")/lib.sh"
current=$(tail -1 "$HISTORY")
version=${1:-$(grep -vFx "$current" "$HISTORY" | tail -1)}
[ -n "$version" ] && have "$version" || { echo "no earlier version available"; exit 2; }
activate "$version"
start_app
smoke
echo "$version" >> "$HISTORY"
echo "rolled back from $current to $version"
