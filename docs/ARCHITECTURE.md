# Architecture

A small video-advert studio. A signed-in user describes a product, gets a job ID at once, and watches the job finish. Generation is simulated by a 30 to 90 second wait that ends in an animated SVG. All data is fictional.

## System diagram

```mermaid
flowchart LR
  user["Browser<br/>React app"]
  subgraph front["network: front"]
    edge["edge (Nginx)<br/>static files, rate limits, bot and<br/>attack rules, security headers"]
    probe["probe<br/>synthetic visitor, every 30 s"]
  end
  subgraph app["network: app (internal)"]
    api["api (FastAPI)<br/>sessions, validation, RBAC,<br/>per-account limits"]
  end
  subgraph data["network: data (internal, no internet)"]
    pg[("PostgreSQL<br/>jobs, credits, ledger, audit<br/>row level security")]
    redis[("Redis<br/>queue, rate-limit counters")]
    disp["dispatcher<br/>outbox, lease recovery"]
    worker["worker (Celery)<br/>simulated generation"]
    media[/"private media volume"/]
  end
  subgraph mon["monitoring"]
    prom["Prometheus"] --> am["Alertmanager"] --> sink["alert-sink<br/>(stand-in for a pager)"]
    graf["Grafana"] --> prom
  end
  user -->|":8080"| edge
  probe -->|"same path as a visitor"| edge
  edge -->|"/api/*"| api
  api --> pg
  api -->|"limits, challenges"| redis
  api -->|"read only"| media
  disp -->|"take due jobs, reap leases"| pg
  disp -->|"publish job ID"| redis
  redis --> worker
  worker -->|"claim, heartbeat, settle"| pg
  worker --> media
  prom -.->|scrape| edge & api & worker & disp & probe
```

Rendered copy: [architecture.png](evidence/architecture.png). Trust boundaries and threats are in [SECURITY.md](SECURITY.md).

## Life of a job

```mermaid
stateDiagram-v2
  [*] --> queued: submit (credits reserved)
  queued --> running: worker claims it, gets a fencing token and a 60 s lease
  running --> running: heartbeat every 15 s renews the lease
  running --> succeeded: settle (reserved credits charged)
  running --> queued: retryable error or expired lease, attempts left (5 s, 10 s backoff)
  running --> failed: permanent error or third failure (credits released)
  queued --> failed: not started within 6 h (credits released)
```

1. `POST /api/generate` runs one transaction: lock the credit account, look for the idempotency key, check the limit and balance, insert the job, reserve 10 credits, write the ledger entry. It returns `202` and the job ID.
2. The dispatcher polls PostgreSQL every second, publishes due job IDs to Redis, and marks them dispatched. It publishes before it commits.
3. A worker receives the ID and calls `claim_job`. Only a `queued` job can be claimed, so a repeated message finds nothing to do.
4. On success, one transaction marks the job and charges the credits. On failure, one transaction requeues the job or releases the credits.

## Credits

| Event | balance | reserved | Ledger entry |
|---|---|---|---|
| Sign-up | +100 | | `grant` |
| Submit | | +10 | `reserve` |
| Success | -10 | -10 | `charge` |
| Final failure | | -10 | `release` |

What makes a double charge impossible, from the outside in:

- `Idempotency-Key` with `UNIQUE (user_id, idempotency_key)`. The same key with a different body is refused with `409`.
- `claim_job` and `complete_job` are conditional updates on status and fencing token. A worker that lost its lease cannot settle the job.
- A partial unique index allows one `charge` or `release` per job. The database refuses a second one even if every line of application code is wrong.
- The ledger is append-only (trigger), and `credit_mismatches` compares every account with the sum of its ledger. The dispatcher exports the count and an alert fires above zero.

## What happens when something dies

Message delivery is at least once, not exactly once. Every step below is safe to repeat.

| Failure | Result |
|---|---|
| API dies before commit | No job, no reservation. The client retries with the same key. |
| API dies after commit, before answering | The job exists. The retry returns the same job ID. |
| Redis is down | Jobs are accepted and wait in PostgreSQL. Sign-ups pause (the challenge needs Redis). Published after recovery. Meanwhile the API is slow (a login took 15 s) and the per-account limits, including the one on password guessing, are off. The edge's limits per address still apply. [Measured](evidence/redis-down.txt). |
| Redis loses its data | A job dispatched over 60 s ago while the queue is empty is published again (over 15 min ago if the queue is not empty). |
| Dispatcher dies between publish and commit | The message is published twice. The second claim finds nothing. |
| Worker dies before claiming | The job is still `queued` and is published again as above. |
| Worker dies while running | The lease expires within 60 s. The reaper requeues it, or fails it and releases the credits after the third attempt. |
| Worker dies after generating, before settling | Same as above: the video is generated again and charged once. The repeated provider cost is ours, not the user's. |
| Worker dies after settling | Nothing to do. The charge and the status were one transaction. |
| Worker freezes and wakes up later | Its token is stale. `complete_job` returns false and it stops. |

The live versions of these cases are in `scripts/recovery_test.py`, with output in [evidence/recovery.txt](evidence/recovery.txt).

## Decisions

| Decision | Why | Cost |
|---|---|---|
| State changes are SQL functions owned by a role nobody can log in as | The API role cannot update a balance or a job directly, only call functions such as `submit_job`. Status and ledger cannot drift apart. | Business rules live in SQL and need database tests |
| Transactional outbox instead of publishing from the API | Writing to PostgreSQL and Redis in one request can lose a job between the two. | Up to one second before a job is queued |
| One recovery mechanism, the PostgreSQL lease | Celery's late acknowledgement would be a second, competing one with an hour-long timeout. | A crash is noticed after up to 60 s |
| Server-side sessions in an HttpOnly cookie, not JWT | Logout and revocation work at once. No signing key to leak. | One database lookup per request |
| Celery thread pool | A job only waits for a provider, so threads are enough, and metrics stay in one process. | Not suitable for CPU-heavy rendering |
| Nginx serves the frontend and is the gateway | Same origin: no CORS, and the frontend's API address is the relative path `/api`. | Frontend and edge ship as one image |
| Alert on a synthetic journey | In the incident the API was healthy and idle. Only something that behaves like a browser notices. | Uses 10 credits a day on a synthetic account |

## Database

Schema and policies: [`0001_initial.sql`](../backend/migrations/versions/0001_initial.sql), applied by Alembic in the one-shot `migrate` container.

| Role | Can log in | Rights |
|---|---|---|
| `postgres` | only from `migrate` and maintenance scripts | superuser |
| `app_owner` | no | owns tables and functions, not a superuser |
| `edxso_api` | yes | reads the current user's rows through row level security, calls 9 functions. No direct access to `password_hash`, `sessions` or `audit_log`, but it [gets a hash through `login_lookup`](#who-can-get-a-password-hash) |
| `edxso_worker` | yes | reads no table, calls 7 functions |

Redis has one user per role as well, defined in [`start.sh`](../infra/redis/start.sh). It holds nothing that cannot be rebuilt.

| Redis user | Used by | Rights |
|---|---|---|
| `api` | API | counters and sign-up challenges (`rl:*`, `pow:*`) |
| `worker` | worker and dispatcher | the queue and Celery's bookkeeping for it |
| `default` | health check and maintenance inside the container | everything |

`users`, `credit_accounts`, `jobs` and `credit_ledger` have a policy that compares the row's owner with `app.user_id`, which the API sets per transaction. Without it, queries return nothing.

### Who can get a password hash

The API can, because it compares the password itself: PostgreSQL has no Argon2.

| Path | `edxso_api` | `edxso_worker` |
|---|---|---|
| `SELECT password_hash FROM users` | refused, it may read only `id`, `email`, `role` and `created_at` | refused |
| `login_lookup(email)` | **allowed**, returns the ID and hash of the account with exactly that address | refused |
| `register_user(email, hash)` | sets the hash of a new account, cannot change an existing one | refused |

`login_lookup` is `SECURITY DEFINER`: it runs with the rights of `app_owner`, which cannot log in and is not a superuser. It cannot be used to gain more. Its search path is fixed, its SQL is static and takes the address as a parameter, `PUBLIC` may not call it, and neither login role can create an object that shadows a real one. Tests check all of this for every such function.

But the database cannot tell a login from any other call. Whoever controls the API can fetch the hash of every address they know, and try to crack it offline. This is accepted as finding [F-16](SECURITY.md#findings-register).

### Limits of row level security here

- The API chooses `app.user_id`. The policies protect against a forgotten `WHERE`. They do not stop injected SQL that can call functions, because that can set `app.user_id` too. Against injection the API uses parameters everywhere and strict validation.
- An attacker who runs code inside the API can impersonate any user, also an admin, and so grant credits. The grant is still written to the ledger and the audit log.
- The policies do not apply inside the functions, which run as the owner of the tables. Each function filters by itself.
- The worker role reads no table, but it can claim, finish or fail any job. It cannot grant credits or read accounts.
