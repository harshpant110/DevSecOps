# Deployment

## Requirements

Linux or macOS with Docker Engine 27 or later and Compose 2.30 or later, `bash`, `git`, `openssl`, Python 3.10 or later for the live tests, and about 2 GB of free memory. No accounts, no paid services. Tested on Ubuntu with Docker 29.1 and Compose 5.8.

## First start

```bash
scripts/init-env.sh
```

```bash
docker compose up -d --build --wait
```

`init-env.sh` writes `.env` with random passwords (mode 600) and never changes a value in an existing one. After an update that needs new settings, run it again: it adds only the missing ones. Compose then builds the images, waits for the database, runs migrations once, and starts everything in order.

| What | Where | Login |
|---|---|---|
| Studio | http://localhost:8080 | register in the page |
| Grafana | http://localhost:3300 | `admin`, password: `GRAFANA_ADMIN_PASSWORD` in `.env` |
| Prometheus | http://localhost:9090 | none, loopback only |
| Alertmanager | http://localhost:9093 | none, loopback only |

Port taken? Change `EDGE_PORT`, `GRAFANA_PORT`, `PROMETHEUS_PORT` or `ALERTMANAGER_PORT` in `.env`.

## Configuration

Everything is an environment variable, documented in [`.env.example`](../.env.example). Secrets exist only in `.env`, which Git ignores. Compose refuses to start when one is missing. In production, supply the same variables from a secrets manager.

Change before anything but local use: `COOKIE_SECURE=true` (needs TLS in front) and `ALLOW_SIMULATED_FAILURES=false`.

## Deploy a new version

```bash
scripts/deploy.sh
```

The version is the Git commit, so the tree must be clean. The script:

1. builds both images once and tags them with the version. A frontend that points at a developer machine, or an invalid Nginx configuration, fails here
2. dumps the database and proves the dump restores
3. runs the migrations
4. replaces the containers. The worker gets up to 100 seconds to finish running jobs
5. logs in and submits a job as a synthetic visitor. **If that fails, the previous version is started again** and the script exits with 1

There is a short interruption while the API and edge containers are replaced (one replica each). Jobs are not lost.

## Roll back

```bash
scripts/rollback.sh
```

Starts the previous version from its kept image, API and edge first, and runs the same smoke test. Add a version to choose one: `scripts/rollback.sh <version>`. History is in `.deploy/history`.

The database is not rolled back. Therefore a migration must work with the previous version too: first add, deploy the code that uses it, and remove the old column in a later release.

## Stop

```bash
docker compose down
```

This keeps all data. `docker compose down -v` deletes the database, queue and dashboards for good. There is no undo.

## Backup and restore

```bash
scripts/backup.sh
```

Writes `backups/edxso-<time>.dump`, restores it into a scratch database, checks it, and drops the scratch database. The live database is only read. Backups contain password hashes: keep them private, and copy them off this machine for real use.

To restore for real, into a new database so the damaged one is kept ([rehearsed](evidence/restore-rehearsal.txt) in a throwaway stack):

1. `docker compose stop edge api worker dispatcher`
2. `docker compose exec postgres psql -U postgres -c 'CREATE DATABASE edxso_restored'`
3. `docker compose exec -T postgres pg_restore -U postgres --exit-on-error -d edxso_restored < backups/<file>.dump`
4. Check it: `docker compose exec postgres psql -U postgres edxso_restored -c 'SELECT count(*) FROM app.credit_mismatches'`
5. Rename both: `docker compose exec postgres psql -U postgres -c 'ALTER DATABASE edxso RENAME TO edxso_damaged' -c 'ALTER DATABASE edxso_restored RENAME TO edxso'`
6. `docker compose up -d --wait`

Jobs submitted after the backup are gone, together with their charges. Redis needs no backup: the dispatcher publishes waiting jobs again.

## Scale

| Bottleneck | Setting | Note |
|---|---|---|
| Jobs wait too long | `WORKER_CONCURRENCY`, then `WORKER_REPLICAS` | Jobs only wait for the provider, so 25 per worker is cheap |
| API slow | `API_REPLICAS` | Nginx and Prometheus find new replicas by DNS within 10 seconds |

Apply with `docker compose up -d`.

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `run scripts/init-env.sh` in a Compose error | `.env` is missing, or lacks a setting that is new in this version. The script adds it and keeps the rest |
| `port is already allocated` | Another program uses it. Change the port in `.env` |
| `migrate` exited with an error | `docker compose logs migrate`. Nothing else starts until it succeeds |
| `password authentication failed` after editing `.env` | `docker compose up -d migrate`, see [rotate a secret](RUNBOOK.md#rotate-a-secret) |
| `403` from `curl` | The edge refuses declared scripting clients. Use `curl -A Mozilla` |
| `429` | A rate limit. Wait a minute, or 15 after wrong passwords |
| Jobs stay "In queue" | `docker compose ps worker dispatcher`, then their logs |
| Dashboard empty | Wait a minute after the first start |
