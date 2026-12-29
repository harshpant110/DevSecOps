#!/usr/bin/env bash
# Dump the database to backups/, then prove the dump restores by loading it into a scratch database.
# The live database is only read. The scratch database is dropped afterwards.
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077
mkdir -p backups
file=backups/edxso-$(date +%Y%m%d-%H%M%S).dump
scratch=restore_check_$$
psql() { docker compose exec -T postgres psql -v ON_ERROR_STOP=1 -U postgres "$@"; }
docker compose exec -T postgres pg_dump -U postgres -Fc edxso > "$file"
trap 'psql -q -c "DROP DATABASE IF EXISTS $scratch" >/dev/null' EXIT
psql -q -c "CREATE DATABASE $scratch"
docker compose exec -T postgres pg_restore -U postgres --exit-on-error -d "$scratch" < "$file"
echo "$file: $(psql -d "$scratch" -At -c "SELECT count(*) || ' jobs, ' || (SELECT count(*) FROM app.credit_ledger) || ' ledger entries, ' || (SELECT count(*) FROM app.credit_mismatches) || ' mismatches' FROM app.jobs") (restore verified)"
