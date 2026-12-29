#!/usr/bin/env bash
# scripts/deploy.sh [version]   build (once per version), back up, migrate, start, smoke-test.
# If the smoke test fails, the previous version is put back and the exit code is 1.
set -euo pipefail
. "$(dirname "$0")/lib.sh"
version=${1:-$(git rev-parse --short HEAD)}
[[ $version =~ ^[A-Za-z0-9._-]{1,60}$ && $version != current ]] || { echo "bad version"; exit 2; }
if [ $# = 0 ] && [ -n "$(git status --porcelain)" ]; then echo "Commit first: the version is the commit, so the tree must be clean."; exit 2; fi
previous=$(tail -1 "$HISTORY" 2>/dev/null || true)

have "$version" || APP_VERSION=$version docker compose build
[ -n "$(docker compose ps -q postgres)" ] && scripts/backup.sh
activate "$version"
if docker compose up -d --no-build --wait-timeout 200 --wait postgres redis && migrate \
   && start_app && docker compose up -d --no-build --wait prometheus alertmanager grafana \
   && docker compose kill -s HUP prometheus alertmanager && smoke; then # HUP: read changed rules
  echo "$version" >> "$HISTORY"
  echo "deployed $version (previous: ${previous:-none})"
else
  echo "version $version failed"
  [ -n "$previous" ] && { activate "$previous"; start_app; smoke && echo "restored $previous"; }
  exit 1
fi
