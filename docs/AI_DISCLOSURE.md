# AI assistance disclosure

**Tool:** Claude (Anthropic), used through Claude Code on the project owner's computer.
**Project owner:** Harsh Pant. Commits carry the owner's Git identity, by the owner's choice. This page is where the AI's part is stated.

| Work | Who |
|---|---|
| Requirements, technology stack, constraints, Git policy | Harsh Pant, from the assignment |
| Architecture, application code, SQL, infrastructure, dashboards, CI, scripts, tests, documentation | Written by Claude from the owner's brief |
| Running the tests, scans, load tests, crash tests and incident replay | Run by Claude against the real local stack. The outputs in `docs/evidence` and `loadtest/results` are unedited, except that a leaked local password was removed from two files (finding F-07) |
| Screenshots | Taken by a script from the running Grafana, Prometheus and Alertmanager |

## What was checked, and how

Claims in these documents come from commands that were run, listed in [VERIFICATION.md](VERIFICATION.md). The findings F-01, F-06, F-07, F-08, F-09, F-13 and F-14 were mistakes in the AI's own first version, found by running it. F-16 was a wrong statement in the AI's documentation, found by a later independent review.

## What the owner has verified independently

*To be completed by Harsh Pant before submitting.* The assignment asks what **you** verified yourself, and only you can state that. The automated results in this repository do not count as that. Tick a line only after doing it yourself, and delete the lines you did not do. For each one, note the date and what you saw.

**Run it**

- [ ] Started the stack with the two commands in the README and generated a video in the browser
- [ ] Chose the failing "Demo outcome" and saw the reserved credits come back
- [ ] Signed up as a second user, opened the first user's `/api/jobs/<id>` address, and saw that it is not found
- [ ] Ran `scripts/test.sh`, `python3 scripts/security_test.py` and `scripts/scan.sh`, and compared the results with [VERIFICATION.md](VERIFICATION.md)
- [ ] Ran `python3 scripts/recovery_test.py` (7 minutes, see the README for the preparation)
- [ ] Opened Grafana, and saw an alert fire in Prometheus or in the log of `alert-sink`
- [ ] Ran `scripts/deploy.sh`, `scripts/replay-incident.sh` and `scripts/rollback.sh`, and saw the site work again

**Read it, and be able to explain it**

- [ ] `0001_initial.sql`: reserve, charge, release, the lease, and why a retry cannot charge twice
- [ ] [Who can get a password hash](ARCHITECTURE.md#who-can-get-a-password-hash), and what row level security does not stop
- [ ] The findings register, whether you agree with each severity, and with leaving F-10, F-11, F-12, F-15 and F-16 as they are
- [ ] The postmortem, the runbook and the [gap report](VERIFICATION.md#gap-report)

**On GitHub**

- [ ] Opened the latest [Actions run](https://github.com/harshpant110/DevSecOps/actions) and its four jobs
- [ ] Opened the repository signed out, and saw no `.env` or password
