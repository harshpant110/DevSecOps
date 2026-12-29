# Load test

**Question:** what happens when 50 people use the studio at the same time, and what breaks first?

**Answer:** the login broke first, completely. After that fix every job was accepted, and the queue became the bottleneck.

## Method

[`generate.js`](../loadtest/generate.js) (k6 2.4.0) simulates 50 users. All log in at the same moment, submit 2 videos each, and then refresh their dashboard every 2 to 4 seconds for 90 seconds. [`loadtest.sh`](../scripts/loadtest.sh) seeds the 50 fictional users, samples the queue every 5 seconds until the last job is done, and checks the ledger. Jobs take the real 30 to 90 seconds.

```bash
scripts/loadtest.sh my-run
```

Traffic goes through the edge, as in real use. k6 runs on the same computer as the stack.

**Environment:** 12th Gen Intel(R) Core(TM) i5-1235U, 12 threads, 14 GB memory shared with other running projects, Linux 7.0, Docker 29.1. One API container (512 MB limit, 384 MB in run 1), one worker container. Details per run: `loadtest/results/<run>-env.txt`.

## Results

| | 1. Baseline | 2. Login fixed | 3. More worker slots | 4. Separate Redis users |
|---|---|---|---|---|
| Change | | 4 password hashes at a time, 19 MiB each instead of 64 | 25 jobs at a time instead of 4, edge and account limits active | One Redis user per role, no speed change intended |
| Unexpected responses | **100%** | 0% | 0% | 0% |
| API restarts | **5** | 0 | 0 | 0 |
| Jobs accepted | **0 of 100** | 100 of 100 | 100 of 100 | 100 of 100 |
| Requests per second | 45.6 (all errors) | 49.0 | 50.3 | 49.9 |
| Login, median / p95 | 454 / 840 ms (all failed) | 329 / 580 ms | 354 / 619 ms | 336 / 589 ms |
| Submit, median / p95 | | 49 / 152 ms | 36 / 174 ms | 42 / 166 ms |
| Read, median / p95 | | 3.2 / 5.5 ms | 3.5 / 6.5 ms | 3.4 / 6.0 ms |
| Jobs finished per minute | | 4.0 | **20.7** | 21.6 |
| Time until the queue was empty | | 25 min 7 s | **4 min 50 s** | 4 min 37 s |
| Wait before a job starts, median / p95 | | 718 / 1,373 s | **80 / 187 s** | 85 / 192 s |
| Longest Redis queue seen | | 92 | 51 | 39 |
| Failed jobs, ledger mismatches | | 0, 0 | 0, 0 | 0, 0 |

Raw data: [`loadtest/results`](../loadtest/results).

## What broke, and what changed

**1. Memory, at login.** Argon2 is meant to be expensive: with the library's defaults each check takes 64 MiB. FastAPI ran up to 40 at once, and the container was allowed 384 MB. The kernel killed the API, Docker restarted it, and the retries killed it again. Nobody got a session, so no job was created. Because no account is needed to try to log in, this was also a security hole (finding F-01). Now 4 hashes run at a time with OWASP's 19 MiB setting, and the rest wait briefly.

**2. Worker slots.** With 4 slots and an average of 60 seconds per job, 100 jobs need about 25 minutes, and that is what happened. `QueueStalled` fired after 11 minutes, as it should. The jobs only wait for a provider, and the worker used about 4% of one CPU with 25 running. So more slots are nearly free here. Against a real provider, set the number to what its rate limit and your budget allow.

**Not changed:** one API container and 5 database connections were enough at 50 requests per second. More would have been guesswork.

## Limits of this test

- Each configuration ran once. Small differences between runs 2, 3 and 4 mean nothing: job lengths are random. The changes from 0 to 100 jobs and from 25 to 5 minutes do.
- The load generator shares the computer with the stack, and other projects were running.
- During run 2 the API and edge were redeployed after the 50 users had finished, and the worker was replaced once by the rollback test. It finished its running jobs first and lost none, but that added about a minute to the 25.
- After 15 minutes in the queue, run 2's waiting jobs were published a second time, as designed for lost messages. The copies were recognised and skipped: 100 jobs, 100 attempts, 100 charges. The Redis queue length is therefore too high at the end of that run.
- 50 users is what was tested. The maximum was not searched for.
