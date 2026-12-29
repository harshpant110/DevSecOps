# Verification

Everything below was run on 29 December 2026 on the owner's laptop, against the local stack, except the GitHub runs. It was run by the AI assistant. What the owner checked personally belongs in [AI_DISCLOSURE.md](AI_DISCLOSURE.md#what-the-owner-has-verified-independently). Status words:

- **Verified:** built, run, and the result is linked.
- **Partly verified:** built, but some part could not be run here.
- **Blocked:** needs an account or access this project does not have.

## Assignment requirements

### Part A

| Requirement | Status | Implementation | Evidence |
|---|---|---|---|
| **1.** `POST /api/generate` returns a job ID immediately | Verified | [`main.py`](../backend/app/main.py) | Submit median 42 ms under load, [k6 result](../loadtest/results/separate-redis-users-k6.json) |
| Separate worker and queue, 30 to 90 s sleep | Verified | [`worker.py`](../backend/app/worker.py), Redis, Celery | [job result](../loadtest/results/separate-redis-users-jobs.txt) |
| `GET /api/jobs/{id}`, safe retries, failure handling | Verified | [`0001_initial.sql`](../backend/migrations/versions/0001_initial.sql) | [recovery.txt](evidence/recovery.txt), [backend-tests.txt](evidence/backend-tests.txt) |
| Credits: reserve, deduct on success only, no double charge, reconciliation explained | Verified | same, [ARCHITECTURE.md](ARCHITECTURE.md#credits) | same, 0 mismatches after every run |
| **2.** Infrastructure as code | Verified | [`compose.yaml`](../compose.yaml), [`scripts/`](../scripts) | [fresh-clone.txt](evidence/fresh-clone.txt) |
| Reproducible, setup, deployment, rollback, configuration documented | Verified | [DEPLOYMENT.md](DEPLOYMENT.md) | [deployment.txt](evidence/deployment.txt), [incident-replay.txt](evidence/incident-replay.txt) |
| No committed secrets, `.env.example` | Verified, one slip found and fixed | [`init-env.sh`](../scripts/init-env.sh), Gitleaks | [scan-after.txt](evidence/scan-after.txt), findings F-07 and F-14 |
| **3.** Request rate, errors, latency, queue, job failures, worker health | Verified | [`prometheus/`](../infra/prometheus) | [incident-dashboard.png](evidence/incident-dashboard.png) |
| Dashboard and at least three alerts, incident detected within five minutes | Verified: 9 operational alerts, 147 s and 141 s | [`alerts.yml`](../infra/prometheus/alerts.yml) | [incident-replay.txt](evidence/incident-replay.txt), [alert screenshot](evidence/incident-prometheus-alerts.png) |
| Structured JSON logs, journey traceable | Verified | [`logs.py`](../backend/app/logs.py) | [trace.jsonl](evidence/trace.jsonl) |
| **4.** Load test, 50 concurrent users, before and after | Verified | [`loadtest/`](../loadtest) | [LOAD_TEST.md](LOAD_TEST.md) |
| Architecture diagram, dashboard and alert screenshots | Verified | | [`evidence/`](evidence) |

### Part B

| Requirement | Status | Implementation | Evidence |
|---|---|---|---|
| **5.** Blameless postmortem, refund plan, preventing controls | Verified (document) | [POSTMORTEM.md](POSTMORTEM.md) | Incident replayed |
| **6.** Attack surface map | Verified | [SECURITY.md](SECURITY.md#attack-surface) | |
| Bundle and network inspection | Verified | [`check-bundle.mjs`](../frontend/check-bundle.mjs), [`security_test.py`](../scripts/security_test.py) | [security-after.txt](evidence/security-after.txt) |
| Authentication, authorization, cross-user access | Verified | API, SQL roles | same, [backend-tests.txt](evidence/backend-tests.txt) |
| Database permissions, row level security, storage access | Verified. Supabase is not used, so its policies do not apply. The API role has no direct access to password hashes but gets one through `login_lookup` (F-16) | [ARCHITECTURE.md](ARCHITECTURE.md#database) | [backend-tests.txt](evidence/backend-tests.txt) |
| Cloudflare **or equivalent** edge layer | Verified for Nginx. **Blocked** for Cloudflare: no account or domain. Setup documented, not run | [`nginx.conf`](../infra/nginx/nginx.conf), [SECURITY.md](SECURITY.md#edge-protection) | before and after files |
| Controlled scraping test with detection or mitigation | Verified | [`security_test.py`](../scripts/security_test.py) | [security-before.txt](evidence/security-before.txt), [security-after.txt](evidence/security-after.txt), [security-alerts.png](evidence/security-alerts.png) |
| Findings register with retest | Verified: 16 findings, 11 fixed and retested, 4 accepted, 1 open | [SECURITY.md](SECURITY.md#findings-register) | per finding |
| **7.** Dependency, secret and image scans | Verified locally and in CI | [`scan.sh`](../scripts/scan.sh) | [scan-before.txt](evidence/scan-before.txt), [scan-after.txt](evidence/scan-after.txt) |
| Checks in CI, blocking and warning defined | Verified. Latest run on `main` when this was written: [52545343104](https://github.com/harshpant110/DevSecOps/actions/runs/52545343104) for commit 29463ed, all four jobs passed (`tests`, `scans`, `end-to-end`, `release-gate`). Earlier: the [first run](https://github.com/harshpant110/DevSecOps/actions/runs/52542973927) failed in `end-to-end`, because two containers collided while Docker filled the new media volume, and the release gate blocked. The same workflow passed on both Dependabot branches, so the collision is occasional. Its cause, unused folders from the base image, was removed in 514114e, whose [run](https://github.com/harshpant110/DevSecOps/actions/runs/52544610315) was the first on `main` to pass. Newer runs: [Actions](https://github.com/harshpant110/DevSecOps/actions) | [`ci.yml`](../.github/workflows/ci.yml) | [fresh-clone.txt](evidence/fresh-clone.txt) |
| Dependabot | Verified: runs on GitHub and opened two update pull requests, [Python 3.15.3](https://github.com/harshpant110/DevSecOps/pull/1) and [PostgreSQL 19](https://github.com/harshpant110/DevSecOps/pull/2). Neither is merged. Security alerts are not enabled yet | [`dependabot.yml`](../.github/dependabot.yml) | |
| At least two security alerts | Verified: 4, all seen firing | [`alerts.yml`](../infra/prometheus/alerts.yml) | [security-alerts.png](evidence/security-alerts.png), [alert-notifications.jsonl](evidence/alert-notifications.jsonl) |
| Incident response runbook | Verified (document) | [RUNBOOK.md](RUNBOOK.md) | Rollback, trace and rotation steps were used for real |
| Trust-boundary diagram, visual assessment, before and after for two fixes | Verified | | [trust-boundaries.png](evidence/trust-boundaries.png), [security-assessment.png](evidence/security-assessment.png) |

## Commands and results

| Command | Result | Output |
|---|---|---|
| `scripts/test.sh` | 88 passed | [backend-tests.txt](evidence/backend-tests.txt) |
| `promtool test rules`, `check config` | pass, 13 rules | in CI |
| `python3 scripts/security_test.py` | 12 of 30, then 30 of 30 | [before](evidence/security-before.txt), [after](evidence/security-after.txt) |
| `python3 scripts/recovery_test.py` | 13 of 13. The [first run](evidence/recovery-first-run.txt) failed and led to F-14 | [recovery.txt](evidence/recovery.txt) |
| `scripts/loadtest.sh` | 0, 100, 100, 100 of 100 jobs | [LOAD_TEST.md](LOAD_TEST.md) |
| `scripts/scan.sh` | 3 blocking results, then 0 | [before](evidence/scan-before.txt), [after](evidence/scan-after.txt) |
| `scripts/deploy.sh` with a good and a broken version | deployed, and restored | [deployment.txt](evidence/deployment.txt) |
| `scripts/replay-incident.sh`, `scripts/rollback.sh` | alert after 147 s and 141 s, rolled back in 74 s and 13 s | [incident-replay.txt](evidence/incident-replay.txt) |
| Redis commands tried as each user, live | everything allowed before, only the needed ones after | [redis-acl.txt](evidence/redis-acl.txt) |
| Redis paused, then stopped, in a throwaway stack | API answers, but slowly and without account limits | [redis-down.txt](evidence/redis-down.txt) |
| Restore steps from DEPLOYMENT.md, in a throwaway stack | restored, 0 mismatches | [restore-rehearsal.txt](evidence/restore-rehearsal.txt) |
| Network isolation checks (before the Redis change, networks unchanged since) | edge cannot reach the data stores, API and worker cannot reach the internet | [isolation.txt](evidence/isolation.txt) |
| Fresh clone, CI's end-to-end steps | up in 34 s, journey ok, 30 of 30 security checks | [fresh-clone.txt](evidence/fresh-clone.txt) |

### Commit names in the evidence

The unpublished branch history was rebuilt once, to remove a leaked password (F-07) and to correct the author name. Files, messages and dates stayed the same, apart from the leaked line in two result files. Evidence recorded before that uses the old commit names:

| In the evidence | Now |
|---|---|
| 98cbe65 | 7804273 |
| 78e4642 | ef7947b |
| 03e855d | 3697250 |
| 4cb3c2f | 1d249ba |
| ac6f741 | e3ba3f9 |
| 783cb5c | 51d6b70 |

751b3d9 in [fresh-clone.txt](evidence/fresh-clone.txt) was a test copy with the same files as 51d6b70.

## Gap report

Compared with the assignment on 29 December 2026: every deliverable it lists is in the repository. These parts are incomplete:

| Gap | Effect | Who can close it |
|---|---|---|
| The owner's independent verification is not filled in | The assignment asks for it | Owner, [checklist](AI_DISCLOSURE.md#what-the-owner-has-verified-independently) |
| Cloudflare is not configured. The edge rules that were tested are Nginx's | "Cloudflare or an equivalent" is met by the equivalent only | Needs an account and a domain |
| No TLS (F-12) | Required, with `COOKIE_SECURE=true`, before any non-local use | Needs a domain or load balancer |
| Alerts reach a log, not a person | Nobody is woken up | Needs a real channel and its credentials |
| Branch protection is not set on GitHub | `release-gate` reports a failure but cannot stop a push to `main` | Owner, repository settings |
| Dependabot security alerts are off | New vulnerabilities show up only in the daily scan, which has not had a scheduled run yet | Owner, repository settings |

## Known limitations

- **Whoever controls the API controls the accounts.** It can fetch password hashes one address at a time and act as any user (F-16).
- **A Redis outage slows the API and switches off account limits.** Each call that needs Redis waited 5 s, a login 15 s, and 14 of 14 wrong passwords were answered. Only the edge's limits per address remain. [redis-down.txt](evidence/redis-down.txt)
- **Logs stay in Docker** (30 MB per service) and are lost with the container. A real deployment needs central storage.
- **One of each service.** PostgreSQL, Redis and the host are single points of failure, and a deployment interrupts service for some seconds.
- **No email verification, password reset or second factor.**
- **Browser use is not tested automatically.** It was driven with a script during development: success, failure with credits returned, and retry, see [app-finished.png](evidence/app-finished.png).
- **The live database was never restored from a backup.** The steps were rehearsed in a throwaway stack.
- **Queue length can be too high** when jobs wait over 15 minutes, because their messages are published again. The copies do nothing.
