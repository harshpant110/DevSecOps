#!/usr/bin/env bash
# Replays the assignment's incident on the local stack: a frontend that calls http://localhost:8000/api goes live by
# hand, past the pipeline. Prints how long the alert takes. Run scripts/rollback.sh afterwards.
set -euo pipefail
. "$(dirname "$0")/lib.sh"
current=$(tail -1 "$HISTORY")
# The build refuses to produce this bundle, so edit the finished image instead.
docker build -q -t edxso-edge:incident - >/dev/null <<DOCKER
FROM edxso-edge:$current
USER root
RUN sed -i 's|name="api-base" content="/api"|name="api-base" content="http://localhost:8000/api"|' /usr/share/nginx/html/index.html
USER nginx
DOCKER
docker tag "edxso-backend:$current" edxso-backend:incident
[ "${1:-}" = build-only ] && exit
activate incident
docker compose up -d --no-build --no-deps --wait edge 2>/dev/null
echo incident >> "$HISTORY"
start=$(date +%s)
echo "$(date +%T) bad frontend is live"
port=$(docker compose port prometheus 9090)
firing() { curl -sG "http://$port/api/v1/query" --data-urlencode 'query=ALERTS{alertname="UserJourneyBroken",alertstate="firing"}'; }
until [[ $(firing) == *'"metric"'* ]]; do
  sleep 2; [ $(($(date +%s) - start)) -lt 420 ] || { echo "no alert after 7 minutes"; exit 1; }
done
echo "$(date +%T) UserJourneyBroken is firing, $(($(date +%s) - start)) seconds after the deployment"
