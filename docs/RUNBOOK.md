# Runbook

Commands run from the repository root on the host. Grafana: `http://localhost:3300`. Prometheus: `http://localhost:9090`. Alertmanager: `http://localhost:9093`.

## Incident response

One person leads and decides. Another writes down times and actions. Fixing comes before explaining.

### 1. Triage (first 5 minutes)

- Read the alert's `action` line. Open the dashboard: is the user journey working, are the database and workers up?
- Did something just change? `tail .deploy/history` and `git log -5`.
- Set the severity.

| Severity | Meaning | Response |
|---|---|---|
| SEV-1 | Core journey down, wrong charges, or data exposed | Now, everyone needed |
| SEV-2 | Degraded, or an attack that controls are holding | Within 30 minutes |
| SEV-3 | No user impact | Next working day |

### 2. Contain

| Situation | Action |
|---|---|
| Bad release | `scripts/rollback.sh` |
| Abusive address | Add `deny <address>;` in the `server` block of `infra/nginx/nginx.conf`, then deploy. Behind Cloudflare: block it there |
| Taken-over account | [Lock the account](#lock-an-account) |
| Leaked database, Redis or Grafana password | See [Rotate a secret](#rotate-a-secret) |
| Wrong charges | `docker compose stop dispatcher worker`. Submissions still queue safely and credits stay reserved |
| Data exposure | `docker compose stop edge`. The site goes offline and nothing is lost |

#### Lock an account

There is no password reset. This makes the current password useless, then ends every session. Put the address in both lines:

```bash
docker compose exec -T postgres psql -U postgres edxso <<'SQL'
UPDATE app.users SET password_hash = regexp_replace(password_hash, '[^$]+$', repeat('A', 43)) WHERE email = 'someone@example.test';
DELETE FROM app.sessions WHERE user_id = (SELECT id FROM app.users WHERE email = 'someone@example.test');
SQL
```

The old password cannot be brought back. The owner of the account needs a new one, which this demo has no function for.

### 3. Preserve evidence, before changing more

```bash
mkdir -p evidence-incident && docker compose logs --no-color --timestamps > evidence-incident/logs.txt
```

Then run `scripts/backup.sh` and take dashboard screenshots. Container logs rotate at 30 MB per service and disappear when a container is recreated, so do this before deploying. `app.audit_log` and `app.credit_ledger` are append-only. Keep the copy access-restricted: logs contain addresses and user IDs.

### 4. Remediate

Fix the cause, with a test that fails without the fix. CI must pass. Deploy with `scripts/deploy.sh`.

### 5. Recover

- `docker compose run --rm --no-deps probe python -m app.probe --once` succeeds, and the alert resolves.
- Ledger mismatches are 0 and the queue is shrinking.
- Stay on watch for 30 minutes.

### 6. Communicate

| Who | When | What |
|---|---|---|
| Team | At once | Severity, who leads, where to talk |
| Management | SEV-1: within 15 minutes, then every 30 | Impact, what is being done, next update |
| Affected customers | When impact is confirmed | What happened, what it means for them, credits returned, no blame or guesses |
| Legal or data protection | At once if personal data may be exposed | Facts only. They decide on notifying authorities |

Write a blameless postmortem within 5 working days. Example: [POSTMORTEM.md](POSTMORTEM.md).

## Follow one user's journey

Every response carries `X-Request-ID`, and the page shows its first 8 characters with an error. The edge creates it, the API logs it and stores it with the job, and the dispatcher and worker log it again.

```bash
docker compose logs --no-log-prefix edge api dispatcher worker | grep <request ID or job ID>
```

## Alerts

Here alerts reach only Alertmanager, the dashboard and the log of `alert-sink` (`docker compose logs alert-sink`). Nobody is notified until a real channel is added in [`alertmanager.yml`](../infra/alertmanager/alertmanager.yml).

| Alert | First steps |
|---|---|
| `UserJourneyBroken` | `docker compose logs --tail 20 probe` names the failed step. After a deployment: roll back. `page`: the edge. `login` or `generate` with a connection error: the API address in the page is wrong |
| `SignupsWithoutGenerations` | Same, even if the probe is happy |
| `ApiErrorRateHigh` | `docker compose logs api \| grep unhandled_error`. 502 without API logs means the API is down |
| `ApiLatencyHigh` | Compare database connections and CPU. Raise `API_REPLICAS` |
| `ServiceDown` | `docker compose ps`, then that service's logs. Exit code 137 is usually out of memory |
| `DatabaseDown` | `docker compose ps postgres` and its logs. Never delete `pgdata` |
| `QueueStalled` | No worker up: start it. All busy: raise `WORKER_CONCURRENCY` or `WORKER_REPLICAS` |
| `JobFailureRateHigh` | `docker compose logs worker \| grep job_finished`, group by `error_code` |
| `CreditLedgerMismatch` | See below. Do not correct balances by hand |
| `LoginFailureSpike` | `docker compose logs api \| grep login_failed`. One account: guessing. Many accounts: stolen password list, block the source |
| `AuthorizationProbing` | Find the `user_id` behind the 403 and 404 responses. End its sessions if it is deliberate |
| `AbnormalRequestVolume` | Find the `client_ip` in the edge log. Check it is not a school or office before blocking |
| `AdminActivity` | Compare with `SELECT * FROM app.audit_log ORDER BY id DESC LIMIT 10`. Unexpected: end that admin's sessions, treat as SEV-1 |

## Credit reconciliation

The dispatcher does the routine part by itself: expired leases are requeued or refunded every 5 seconds, and jobs that never started are refunded after 6 hours.

If `CreditLedgerMismatch` fires:

1. `docker compose stop dispatcher worker`
2. `docker compose exec postgres psql -U postgres edxso -c 'SELECT * FROM app.credit_mismatches'`
3. Compare with that user's rows in `app.credit_ledger`. The ledger is the record and the account row is the running total.
4. Find how the account row was changed. The application cannot do it, so look for manual SQL.
5. Correct it in a reviewed transaction, add an `audit_log` row, and start the services again.

Goodwill refunds: an admin uses "Administration" on the dashboard. The grant and the audit entry are one transaction. An admin is appointed with:

```bash
docker compose run --rm migrate python -m app.cli set-role someone@example.test admin
```

## Rotate a secret

Edit the value in `.env`, then:

| Secret | Apply |
|---|---|
| `API_DB_PASSWORD`, `WORKER_DB_PASSWORD`, `PROBE_PASSWORD` | `docker compose up -d` (the `migrate` container sets the new password first) |
| `REDIS_PASSWORD`, `REDIS_API_PASSWORD`, `REDIS_WORKER_PASSWORD` | `docker compose up -d` |
| `POSTGRES_PASSWORD` | First `docker compose exec postgres psql -U postgres -c '\password'`, then `docker compose up -d` |
| `GRAFANA_ADMIN_PASSWORD` | `docker compose exec grafana grafana cli admin reset-admin-password <new>` |

If a secret reached Git, rotate it first. Removing it from history does not make it secret again.
