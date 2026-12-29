#!/usr/bin/env bash
# scripts/loadtest.sh <run-name>: 50 concurrent users, then watch the queue until every job of the run has finished.
# Writes loadtest/results/<run-name>-{k6.json,queue.csv,jobs.txt,env.txt}
set -euo pipefail
cd "$(dirname "$0")/.."
run=${1:?usage: scripts/loadtest.sh <run-name>}
[[ $run =~ ^[a-z0-9-]{1,40}$ ]] || { echo "run name: lowercase letters, digits, dashes"; exit 2; }
out=loadtest/results/$run
set -a; . ./.env; set +a
sql() { docker compose exec -T postgres psql -U postgres edxso -At -F, -c "$1"; }

[ "$(sql "SELECT count(*) FROM app.jobs WHERE idempotency_key LIKE 'load-$run-%'")" = 0 ] || { echo "run '$run' already exists, pick another name"; exit 2; }
docker compose run --rm migrate python -m app.cli seed-loadtest 50

{
  date -Is; uname -sr; lscpu | grep 'Model name'; echo "CPUs: $(nproc)"; free -h | sed -n 2p
  docker version --format 'Docker {{.Server.Version}}'
  # Exact names only: a looser pattern once copied WORKER_DB_PASSWORD into this file (finding F-07).
  grep -E '^(GENERATION_MIN_SECONDS|GENERATION_MAX_SECONDS|WORKER_CONCURRENCY|WORKER_REPLICAS|API_REPLICAS|DB_POOL_SIZE)=' .env
  docker compose ps --format '{{.Service}} {{.Image}}' | sort | uniq -c
  echo "API restarts before: $(docker compose ps -q api | xargs docker inspect -f '{{.RestartCount}}' | paste -sd+ | bc)"
} > "$out-env.txt"

echo "seconds,redis_queue,queued,running,succeeded,failed" > "$out-queue.csv"
sample() {
  local q; q=$(docker compose exec -T redis redis-cli --no-auth-warning llen generate)
  echo "$SECONDS,$q,$(sql "SELECT count(*) FILTER (WHERE status='queued'), count(*) FILTER (WHERE status='running'),
    count(*) FILTER (WHERE status='succeeded'), count(*) FILTER (WHERE status='failed') FROM app.jobs WHERE idempotency_key LIKE 'load-$run-%'")" >> "$out-queue.csv"
}
SECONDS=0
( while sleep 5; do sample; done ) & sampler=$!
trap 'kill $sampler 2>/dev/null || true' EXIT

docker run --rm --network edxso_front --user "$(id -u):$(id -g)" -v "$PWD/loadtest:/scripts:ro" -v "$PWD/loadtest/results:/results" \
  -e BASE_URL=http://edge:8080 -e RUN_ID="$run" -e LOADTEST_PASSWORD grafana/k6:2.4.0 run --quiet /scripts/generate.js 2>&1 | tee "$out-k6.log" || true

while [ "$(sql "SELECT count(*) FROM app.jobs WHERE idempotency_key LIKE 'load-$run-%' AND status IN ('queued','running')")" != 0 ]; do sleep 5; done
kill $sampler
{
  sql "SELECT 'jobs: ' || count(*), 'succeeded: ' || count(*) FILTER (WHERE status='succeeded'), 'failed: ' || count(*) FILTER (WHERE status='failed'),
         'attempts: ' || sum(attempts) FROM app.jobs WHERE idempotency_key LIKE 'load-$run-%'"
  sql "SELECT 'first submit to last finish: ' || round(extract(epoch FROM max(finished_at) - min(created_at))) || ' s',
         'jobs per minute: ' || round(count(*) * 60 / extract(epoch FROM max(finished_at) - min(created_at)), 1) FROM app.jobs WHERE idempotency_key LIKE 'load-$run-%'"
  sql "SELECT 'queue wait median/p95/max: ' || round(percentile_cont(0.5) WITHIN GROUP (ORDER BY w)::numeric) || ' / ' || round(percentile_cont(0.95) WITHIN GROUP (ORDER BY w)::numeric) || ' / ' || round(max(w)::numeric) || ' s'
         FROM (SELECT extract(epoch FROM started_at - created_at) AS w FROM app.jobs WHERE idempotency_key LIKE 'load-$run-%') t"
  echo "accounts that disagree with their ledger: $(sql 'SELECT count(*) FROM app.credit_mismatches')"
  echo "API restarts after: $(docker compose ps -q api | xargs docker inspect -f '{{.RestartCount}}' | paste -sd+ | bc)"
} | tee "$out-jobs.txt"
