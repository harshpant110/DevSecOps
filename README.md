# EDXSO DevSecOps project

A small AI advertisement studio, built for the EDXSO DevSecOps and Product Security Intern Assignment 1. A user describes a product, gets a job ID immediately, and a background worker makes the video. It is about what surrounds that: a queue that loses no jobs, credits that are never charged twice, monitoring that notices when users are stuck, and security that was tested.

Video generation is **simulated** (a 30 to 90 second wait and an animated picture). All users, products and incidents are **fictional**. Everything runs locally and free.

![Dashboard during the replayed incident](docs/evidence/incident-dashboard.png)

## Start

Needs Docker with Compose, `bash`, `git`, `openssl`, and about 2 GB of free memory.

```bash
scripts/init-env.sh
```

```bash
docker compose up -d --build --wait
```

![One ready video, one failed with credits returned, one ready after a retry](docs/evidence/app-finished.png)

Open http://localhost:8080, create an account with any made-up address such as `maya@example.test`, and generate a video. "Demo outcome" lets you see a failure and its refund. Grafana is at http://localhost:3300 (user `admin`, password in `.env`).

To stop and keep all data: `docker compose down`. Configuration, deployment, rollback, backup and troubleshooting: [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

## How it works

![Architecture](docs/evidence/architecture.png)

- `POST /api/generate` reserves credits and creates the job in one PostgreSQL transaction, then returns the job ID. `GET /api/jobs/{id}` reports progress.
- A dispatcher moves committed jobs to Redis. Celery workers claim them in PostgreSQL, which is the only source of truth.
- Success charges the reservation. Final failure releases it. The database refuses a second settlement of the same job.
- A worker that dies loses its lease, and the job is retried. Messages may arrive twice, and that is harmless.
- A synthetic visitor uses the site every 30 seconds, so an outage like the one in the assignment is noticed within minutes.

## Results

Measured on one laptop. Details and raw output are in the linked documents.

| | Before | After |
|---|---|---|
| 50 users log in at once | API killed 5 times, 0 of 100 jobs accepted | 0 errors, 100 of 100 jobs accepted and finished |
| Time to finish 100 jobs | 25 min 7 s with 4 worker slots | 4 min 37 s with 25 |
| Security checks passed | 12 of 30 | 30 of 30 |
| High or critical image vulnerabilities | 37 | 0 |
| Broken frontend goes live | The assignment's incident was found by users | Alert after 147 and 141 s in two replays, rolled back with one command |
| Credits charged twice or lost, in every test | | 0 |

## Test it

| Command | What it does | Time |
|---|---|---|
| `scripts/test.sh` | Backend tests on real PostgreSQL and Redis, in a throwaway stack | 1 min |
| `python3 scripts/security_test.py` | Access control, exposure, bots, scraping, guessing, against the running stack | 1 min |
| `python3 scripts/recovery_test.py` | Kills the worker, stops Redis, loses the queue, sends a malformed message. Run `docker compose run --rm migrate python -m app.cli seed-loadtest 50` first | 7 min |
| `scripts/loadtest.sh <name>` | 50 concurrent users, then watches the queue drain | 6 min |
| `scripts/scan.sh` | Secrets, dependencies, Dockerfiles, images | 1 min |
| `scripts/replay-incident.sh` | Puts the broken frontend live and times the alert. Needs one `scripts/deploy.sh` before, `scripts/rollback.sh` after | 3 min |

## Documents

| | |
|---|---|
| [Architecture](docs/ARCHITECTURE.md) | Diagrams, job life cycle, crash behaviour, decisions, database roles |
| [Deployment](docs/DEPLOYMENT.md) | Setup, configuration, deploy, rollback, backup, scaling, troubleshooting |
| [Security](docs/SECURITY.md) | Trust boundaries, attack surface, findings register, Cloudflare setup, limits of the controls |
| [Load test](docs/LOAD_TEST.md) | Method, before and after, what broke first |
| [Postmortem](docs/POSTMORTEM.md) | The fictional incident |
| [Runbook](docs/RUNBOOK.md) | Incident response, alerts, credit reconciliation, secret rotation |
| [Verification](docs/VERIFICATION.md) | Every requirement with its status and evidence, commands and results, gaps and known limitations |
| [Contributing](CONTRIBUTING.md) | Engineering, security and commit rules |
| [AI disclosure](docs/AI_DISCLOSURE.md) | What AI did and what was verified |

## Layout

```
backend/     API, worker, dispatcher, probe, migrations, tests
frontend/    React app and the bundle check
infra/       Nginx, Prometheus, Alertmanager, Grafana
loadtest/    k6 script and results
scripts/     deploy, rollback, backup, tests, scans, incident replay
docs/        documents, and evidence/ with raw output and screenshots
.github/     CI and Dependabot
```

## Continuous integration

Every pull request and every push to `main` runs the tests, all scans, and the whole stack end to end. The `release-gate` job fails on a failed test, any secret, a HIGH or CRITICAL vulnerability that has a fix, a HIGH or CRITICAL misconfiguration, a frontend that points at a developer machine, or a failed user journey. Lower severities and vulnerabilities without a fix are printed as warnings. The scans are also scheduled daily, so that a newly published vulnerability turns the run red. Branch protection is not enabled on GitHub yet, so a failed gate is visible but does not stop a push.
