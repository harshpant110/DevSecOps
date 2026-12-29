# Postmortem: Generate Video failed for four hours after a manual frontend deployment

**Fictional incident** from the EDXSO assignment. Blameless: it describes what the system allowed, not who did it.

| | |
|---|---|
| Severity | SEV-1: the core paid feature was unavailable and customers were charged for it |
| Duration | At most 4 h 05 min (10:05 to 14:10 IST). First known failure 10:20, so at least 3 h 50 min |
| Time to detect | 2 h 20 min from the first known failure, by a customer on WhatsApp |
| Time to diagnose, then fix | 50 min from the complaint, then 40 min |
| Status | Service restored. **312 generations still need reconciliation** |

## Summary

On a Friday morning a new frontend version was deployed by hand. It was built with a developer's setting, so browsers sent API requests to `http://localhost:8000/api`, which on a customer's computer is nothing. Sign-ups went on, every Generate Video click failed, and credits were still deducted. Nothing alerted. A customer complaint started the investigation 2 h 20 min after the first failure. Restoring the old version ended the outage. 312 generations had failed and their credits had not been returned.

## Impact

- 312 failed generations. The number of distinct users is not in the timeline and must come from the data. It is at most 312.
- Credits were taken for videos that were never made. At this demo's price of 10 credits that would be 3,120 credits. The real price per video is not in the timeline.
- New customers met a broken product in their first session. Sign-ups continuing made the business look healthy.

## Timeline (IST)

| Time | Event | |
|---|---|---|
| 10:05 | New frontend version deployed manually | |
| 10:20 | Sign-ups continue, every Generate Video click fails, credits are deducted | first known failure |
| 12:40 | First customer complaint on WhatsApp | **detected**, +2 h 20 min |
| 13:30 | A developer finds the frontend calling `http://localhost:8000/api` | **diagnosed**, +50 min |
| 14:10 | Old version restored manually. 312 failures, no refunds yet | **mitigated**, +40 min |

## Root cause

The API address was compiled into the frontend from the environment of whoever built it, and nothing between that build and the customers checked the result.

### An open question about the credits

The two symptoms do not fit together completely. If the browser never reached our API, the API cannot have deducted anything. So credits must have been deducted by **another path that did not depend on the generate request succeeding**, for example a separate call from the frontend to a different service before generation. Sign-ups working points the same way: they did not use the broken address either. The timeline does not say which path. Corrective action 6 is to find it, because restoring the frontend did not fix it: any failed generation would still cost the customer.

## Contributing factors

- A manual deployment, with no pipeline, no second person and no recorded previous version. The rollback was manual too and took 40 minutes.
- No smoke test after deployment. One click on Generate would have shown the problem at 10:06.
- Deduction and generation were separate steps, so one could happen without the other.
- Failures happened in the customer's browser. Server-side error rates stayed normal.

## Detection gap

Server monitoring looks for requests that fail. Here the requests never arrived, so error rate, latency and uptime all looked healthy. Two signals would have shown it: a synthetic user who generates a video, and the ratio between sign-ups and new jobs.

## Who was affected, and giving the credits back

Do this in the order below. Step 1 changes nothing.

1. **List candidates.** From 10:05 to 14:10, plus 30 minutes for pages left open: every credit deduction without a successful generation. Cross-check three sources: the credit records, the job records, and web server logs for users who loaded the page and never reached `/api/generate`. The total should explain 312. Investigate a difference before paying out.
2. **Preserve evidence.** Export the list and the logs to restricted storage before changing anything.
3. **Dry run.** Produce user, job or deduction ID, amount. A second person reviews the totals and ten random rows.
4. **Refund with an idempotent key**, one per original deduction, such as `refund:<deduction id>` under a unique constraint. Running it twice then changes nothing. Never edit balances directly: add compensating ledger entries.
5. **Verify.** Every balance equals the sum of its ledger, and refunds equal the reviewed total.
6. **Tell customers** what happened, what they got back, and that they need to do nothing. Contact everyone affected, not only those who complained.

In this repository the same query is short, because status and ledger commit together:

```sql
-- Final failures that kept the customer's money. Always empty here: a unique index and one transaction guarantee it.
SELECT j.user_id, j.id, j.cost, j.finished_at FROM app.jobs j
LEFT JOIN app.credit_ledger l ON l.job_id = j.id AND l.kind = 'release'
WHERE j.status = 'failed' AND l.id IS NULL;
```

Goodwill credits use the audited admin function (`POST /api/admin/credits`), described in the [runbook](RUNBOOK.md#credit-reconciliation).

## Corrective actions

Owners are roles, because the timeline names nobody. "Built" means it exists and was tested in this repository, not at EDXSO.

| # | Action | Type | Owner | Priority | Due | Here |
|---|---|---|---|---|---|---|
| 1 | Reconcile and refund the 312 generations, and write to those customers | Repair | Support lead, Backend lead | P0 | 1 working day | Procedure above |
| 2 | Refuse to build a frontend that points at a developer or non-HTTPS address | Prevent | Frontend lead | P0 | 2 days | Built: `check-bundle.mjs`, run by the image build |
| 3 | Deploy only through a script that smoke-tests the real journey and restores the previous version on failure | Prevent | DevOps | P0 | 1 week | Built: `scripts/deploy.sh` |
| 4 | Synthetic journey every 30 seconds, paging after 2 minutes | Detect | SRE | P0 | 1 week | Built: `UserJourneyBroken`. It reaches a log here, not a pager |
| 5 | Reserve credits and charge only on success, in the same transaction as the job | Prevent | Backend lead | P0 | 2 weeks | Built |
| 6 | Find out which path deducted credits without a generation, and remove it | Investigate | Backend lead | P0 | 2 days | Not applicable |
| 7 | Alert when people sign up and nobody creates a job | Detect | SRE | P1 | 1 week | Built: `SignupsWithoutGenerations` |
| 8 | One-command rollback to a kept image, practised monthly | Mitigate | DevOps | P1 | 2 weeks | Built: `scripts/rollback.sh` |
| 9 | Use a relative API address so no build needs an environment-specific value | Prevent | Frontend lead | P1 | 1 week | Built |
| 10 | Avoid risky releases when few people are around to watch, and name a watcher for each | Process | Engineering manager | P2 | 1 week | Policy |

## What would have changed the outcome

| Control | Effect |
|---|---|
| Bundle check (2) or smoke test (3) | No incident: the version never reaches customers |
| Synthetic journey (4) | Detected in under 5 minutes instead of 2 h 20 min |
| Sign-up and job ratio (7) | Detected within minutes, from real traffic |
| One-command rollback (8) | Mitigated in minutes instead of 40 |
| Charge on success (5) | Failures stay annoying, but cost customers nothing |

## Replay

The incident was replayed on the local stack: a frontend with `http://localhost:8000/api` was put live by hand, past the pipeline. Output: [incident-replay.txt](evidence/incident-replay.txt). Screenshots: [dashboard](evidence/incident-dashboard.png), [firing alerts](evidence/incident-prometheus-alerts.png).

| | Incident | Replay |
|---|---|---|
| Detection | 2 h 20 min, by a customer | 2 min 27 s, by `UserJourneyBroken` |
| Rollback | 40 min, by hand | 13 to 74 s, with one command |
| Credits lost | 312 generations | none |
| Same frontend through the normal build | | refused, see [bad-frontend-build-refused.txt](evidence/bad-frontend-build-refused.txt) |

One difference: in this application sign-up uses the same API address, so real visitors could not have signed up either. For `SignupsWithoutGenerations`, five fictional sign-ups were sent directly to the API.

