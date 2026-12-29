# shellcheck shell=bash disable=SC2034
# Sourced by deploy.sh and rollback.sh.
cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit
IMAGES=(edxso-backend edxso-edge)
APP=(api worker dispatcher edge probe alert-sink)
HISTORY=.deploy/history
mkdir -p .deploy

have() { for i in "${IMAGES[@]}"; do docker image inspect "$i:$1" >/dev/null 2>&1 || return 1; done; }
activate() { for i in "${IMAGES[@]}"; do docker tag "$i:$1" "$i:current"; done; }
smoke() { docker compose run --rm --no-deps -T probe python -m app.probe --once; }
# Application containers only: an older image does not know newer migrations, so "migrate" must not run on rollback.
# Customer-facing services first: a worker may need up to 100 seconds to finish its running jobs.
start_app() { docker compose up -d --no-build --no-deps --wait api edge && docker compose up -d --no-build --no-deps --wait "${APP[@]}"; }
# Uses the service's own container, not "run --rm": Compose restarts that container as a dependency later, and one left
# over from before a password rotation would put the old password back (finding F-14).
migrate() {
  docker compose up -d --no-build --no-deps migrate
  [ "$(docker wait "$(docker compose ps -aq migrate)")" = 0 ] || { docker compose logs --tail 30 migrate; return 1; }
}
