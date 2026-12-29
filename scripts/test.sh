#!/usr/bin/env bash
# Backend tests against real PostgreSQL and Redis, in a throwaway stack. Extra arguments go to pytest.
set -euo pipefail
cd "$(dirname "$0")/.."
# -p beats COMPOSE_PROJECT_NAME and any "name:", so this can never touch the real stack's containers.
tc() { docker compose -p edxso-test -f compose.test.yaml "$@"; }
trap 'tc down -v >/dev/null 2>&1' EXIT
tc build -q tests
tc run --rm --quiet-pull tests python -m pytest -q -p no:cacheprovider "$@"
