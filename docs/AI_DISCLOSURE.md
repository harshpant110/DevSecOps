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

Claims in these documents come from commands that were run, listed in [VERIFICATION.md](VERIFICATION.md). The findings F-01, F-06, F-07, F-08, F-09, F-13 and F-14 were mistakes in the AI's own first version, found by running it.

## What the owner has verified independently

*To be completed by Harsh Pant before submitting.* The assignment asks what **you** verified yourself, and only you can state that. Suggested minimum:

- [ ] Started the stack from a fresh clone and generated a video
- [ ] Ran `scripts/test.sh`, `scripts/security_test.py` and `scripts/recovery_test.py`, and compared the results
- [ ] Read `0001_initial.sql` and can explain reserve, charge, release and the lease
- [ ] Replayed the incident and rolled back
- [ ] Read the postmortem and the findings register, and agrees with the severities
