# Security assessment

Scope: this repository running on `localhost`, with synthetic users. No EDXSO system, third-party site or real account was tested. Tests were bounded to a few hundred requests each.

## Trust boundaries

```mermaid
flowchart LR
  subgraph z0["UNTRUSTED: internet"]
    v["Visitor, scraper, AI agent"]
    js["Our JavaScript in their browser<br/>public, can be read and changed"]
  end
  subgraph z1["EDGE"]
    n["Nginx (Cloudflare in front, in production)<br/>volume, declared bots, attack strings,<br/>path allowlist, headers, overwrites client IP and request ID"]
  end
  subgraph z2["APPLICATION: no internet route"]
    a["API<br/>who are you, may you, how often<br/>role edxso_api: own rows,<br/>plus login and session functions"]
  end
  subgraph z3["PRIVATE: no internet route, data stores unreachable from the edge"]
    w["Worker and dispatcher<br/>prompt template, business logic<br/>role edxso_worker: no table access"]
    d[("PostgreSQL<br/>row level security, credit functions")]
    r[("Redis<br/>one user per role")]
    m[/"Media volume"/]
  end
  subgraph z4["OPERATIONS: loopback only"]
    o["Grafana, Prometheus, Alertmanager"]
  end
  v --> js
  js ==>|"boundary 1: HTTP"| n
  n ==>|"boundary 2: /api only"| a
  a ==>|"boundary 3: session user, SQL role"| d
  a --> r
  a -->|read only| m
  w --> d
  r --> w
  w --> m
  o -.->|metrics| n & a & w
```

Rendered: [trust-boundaries.png](evidence/trust-boundaries.png). One-page visual assessment: [security-assessment.png](evidence/security-assessment.png).

## Attack surface

| Surface | Reachable by | Exposes | Protection |
|---|---|---|---|
| `/`, `/assets/*` | anyone | HTML, JS, CSS | page rate limit, CSP, bundle check |
| `POST /api/auth/register`, `GET /api/auth/challenge` | anyone | free credits | proof of work, 30 sign-ups a minute per address |
| `POST /api/auth/login`, `logout` | anyone | sessions | 10 attempts per 15 min per account and address, 100 per account, equal timing and message |
| `GET /api/me`, `/api/jobs`, `/api/jobs/{id}`, `/api/jobs/{id}/result`, `/api/credits` | signed-in user | own data | session, ownership filter, row level security, 120 requests a minute per user, pages of 20 |
| `POST /api/generate` | signed-in user | worker time, credits | the above, idempotency key, 5 active jobs, strict schema |
| `GET /api/admin/stats`, `POST /api/admin/credits` | `admin` role | totals, credit grants | role checked in the API and again in the database, audit log, alert |
| Every other path | anyone | nothing | 404 |
| PostgreSQL, Redis, API port, `/metrics` | containers on the internal networks | everything | not published, passwords, separate roles |
| Grafana (login), Prometheus and Alertmanager (no login) | this computer | operational data | bound to 127.0.0.1 |
| Media volume | worker writes, API reads | generated videos | no URL, served only after the ownership check |
| Third parties | none at run time | | images and packages are pinned and scanned |

Domains: none, the stack is local. Roles: anonymous, `user`, `admin`. There are no file uploads.

## What is public and what is secret

Everything sent to a browser is public. In the bundle that is the interface, endpoint paths, validation limits and the API address `/api`. None of it grants access.

Kept on the server: the prompt template (worker only), database and Redis passwords, prices as enforced, and limits. The template carries the marker `EDXSO-PROPRIETARY-PROMPT`, and tests look for it in the bundle and in API responses. The bundle contains no source maps. Network traffic was reviewed through the same test: responses hold only the fields the page shows, plus a request ID.

One caveat: a user can see what the generated video looks like, and with enough samples may infer how it is made. Hiding the prompt does not prevent that.

## How it was tested

| Test | Covers | Command |
|---|---|---|
| Backend tests | sessions, isolation, admin, validation, injection strings, both database roles, credits | `scripts/test.sh` |
| Live tests through the edge | access control, exposure, headers, bots, scraping, guessing | `python3 scripts/security_test.py` |
| Scans | secrets in Git history, dependencies, Dockerfiles, images | `scripts/scan.sh` |

Results: [security-before.txt](evidence/security-before.txt) (12 of 30 pass), [security-after.txt](evidence/security-after.txt) (30 of 30), [backend-tests.txt](evidence/backend-tests.txt), [scan-before.txt](evidence/scan-before.txt), [scan-after.txt](evidence/scan-after.txt).

"Before" is the first working version, which had access control but no abuse protection yet. It was committed (`git log`) and tested before the hardening, so both runs are real.

## Findings register

| ID | Severity | Asset | Finding and evidence | Business impact | Fix | Owner | Retest |
|---|---|---|---|---|---|---|---|
| F-01 | **High** | API | 50 simultaneous logins killed the API: each password hash took 64 MiB and nothing capped how many ran at once. 5 restarts, 0 of 100 jobs accepted. [baseline-k6.json](../loadtest/results/baseline-k6.json) | Anyone can take the product down without an account | At most 4 hashes at once, OWASP's 19 MiB parameters, 512 MB limit | Backend | **Fixed.** 0 errors, 100 of 100 jobs. [fix1-login-k6.json](../loadtest/results/fix1-login-k6.json) |
| F-02 | **High** | API, accounts | No limit on password guessing, reading or page loads: 30 of 30 guesses, 300 of 300 list reads (453/s) and 300 of 300 pages (702/s) answered | Account takeover, bulk copying, cost | Edge limits by address, API limits by account | Backend, DevOps | **Fixed.** 10 of 30, 118 of 300, 40 of 300 |
| F-03 | Medium | Credits | Scripts could register accounts without limit, 100 free credits each | Paid generation given away | Single-use proof of work, 30 sign-ups a minute per address | Backend | **Fixed**, raises the cost only. `422` without a solution |
| F-04 | Medium | Browser | No CSP, framing, sniffing or referrer headers | Script injection and clickjacking have no second barrier | Strict CSP and headers at the edge | Frontend | **Fixed.** 5 of 5 present |
| F-05 | Low | Edge | Unknown paths such as `/.env` answered 200 with the app page, and the server version was shown | Hides real mistakes, helps attackers choose exploits | Allowlist of paths, `server_tokens off` | DevOps | **Fixed.** 404 |
| F-06 | **High** | Images | Published base images carried 1 critical and 36 high vulnerabilities with fixes available | Known exploits in the exposed container | `apk upgrade` at build, curl and pip removed, scan blocks release | DevOps | **Fixed.** 0 known vulnerabilities |
| F-07 | Medium | Repository | A load-test script copied `WORKER_DB_PASSWORD` into two result files, which were committed locally. Found by Gitleaks before any push | Database access for the worker role, if the database were reachable | Files cleaned, exact names in the script, password rotated, local history rebuilt | DevOps | **Fixed**, together with F-14. The old value is refused by every database role and held by no container. The branch history was rebuilt without it before any push, and Gitleaks finds nothing in it. See [commit names](VERIFICATION.md#commit-names-in-the-evidence) |
| F-08 | Medium | Monitoring | Two security alerts were blind. Counters that first appear above zero look unchanged to Prometheus, so 441 rejected requests raised nothing. And the new login limit kept failures below the alert threshold | Attacks go unnoticed | Series start at zero, throttled logins count | SRE | **Fixed.** Alert fired on the repeat, rule test added |
| F-09 | Low | Test tooling | The test stack inherited the project name from `.env` and replaced the running database container. The volume was not affected | A test run could interrupt a real service | Explicit project name in `scripts/test.sh` | DevOps | **Fixed.** Tests ran beside the live stack |
| F-10 | Low | Accounts | Registration says when an email is taken | Reveals who has an account | Needs email verification, which needs a mail service | Product | Accepted. Slowed by F-03's fix |
| F-11 | Low | Monitoring | Prometheus and Alertmanager have no login | Local users can read metrics and silence alerts | Bind to loopback here. Put behind single sign-on when shared. The metrics network also lets its containers reach each other's metrics ports (not PostgreSQL or Redis, see [isolation.txt](evidence/isolation.txt)). For the API that is the application port, so a compromised probe or monitoring container could call it past the edge, without address limits and with a forged client address. Sessions, ownership checks and account limits still apply | SRE | Accepted for local use |
| F-12 | Medium | Transport | The local stack uses HTTP, so the session cookie has no `Secure` flag | Session theft on a network | TLS at Cloudflare or a load balancer, then `COOKIE_SECURE=true` | DevOps | **Open**, required before any non-local use. See [below](#why-there-is-no-local-tls-f-12) |
| F-13 | Low | Redis | API and worker share one Redis password | Someone with that password could empty the queue or reset limits. Redis holds no credits, and lost messages are republished | One Redis user per role: the API may only touch rate-limit counters and sign-up challenges, the worker and dispatcher only the queue. No administrative commands for either. [`start.sh`](../infra/redis/start.sh) | Backend | **Fixed.** 38 forbidden commands refused in tests. Live before and after: [redis-acl.txt](evidence/redis-acl.txt) |
| F-14 | Medium | Deployment | The rotation for F-07 was undone about 10 minutes later. Deployments ran migrations in a throwaway container, so Compose kept an older one with the old password in its environment. Starting the worker again ran that one too, and it put the leaked password back. Found by the crash test: the worker could no longer log in, while its health check stayed green. [recovery-first-run.txt](evidence/recovery-first-run.txt) | A leaked password works again, and generation stops | Deployments replace that container. A worker that cannot log in now exits, which raises `ServiceDown` and fails the deployment | DevOps | **Fixed.** After stopping and starting the worker and Redis, the old password is refused and the new one works. [recovery.txt](evidence/recovery.txt) |
| F-15 | Low | Worker | A queue message that is not valid JSON makes Celery stop the worker. Found while testing F-13 | Generation pauses for some seconds. Before F-13 was fixed, the API's password was enough to do it | Only the worker's own Redis user can write to the queue, and Docker restarts the worker | Backend | Accepted. The restart is tested in [recovery.txt](evidence/recovery.txt) |
| F-16 | Medium | Accounts | [ARCHITECTURE.md](ARCHITECTURE.md#who-can-get-a-password-hash) said the API's database role cannot read password hashes. It cannot read the column, but `login_lookup` returns the hash of any address it is given, and `create_session` opens a session for any user. Found in a document review, no way to abuse it from outside was found | Someone who controls the API can crack hashes offline and act as any user | Documentation corrected, tests list exactly which functions each role may call. Closing it needs a separate login service with its own database role | Backend | Accepted. The API must verify passwords. Hashes are Argon2id, and one call returns one known address |

Severity is judgement: ease of attack times damage, for a product like this one on the internet.

### Why there is no local TLS (F-12)

Here the only network the cookie crosses is this computer's loopback interface: every port is bound to `127.0.0.1`. A self-signed certificate would add a browser warning that teaches people to click through, and would prove nothing about production. So F-12 stays open instead of being marked fixed.

In production: a real certificate at Cloudflare or a load balancer, a redirect from HTTP to HTTPS, an HSTS header at the edge, `COOKIE_SECURE=true` (the default outside this local `.env`), and an encrypted hop to the origin, for example Cloudflare Tunnel. Then retest that the cookie carries `Secure` and that plain HTTP is refused.

## Edge protection

Active and tested here is the Nginx configuration in [`nginx.conf`](../infra/nginx/nginx.conf). **Cloudflare is not active.** It needs an account and a domain, which this project does not have. The setup below follows Cloudflare's documentation as read on 29 December 2026 and has not been run.

| Need | Here (Nginx, API) | On Cloudflare Free |
|---|---|---|
| Floods | 10 pages/s, 100 API requests/s, 5 auth requests/s per address | Always-on DDoS protection, plus the single [rate limiting rule](https://developers.cloudflare.com/waf/rate-limiting-rules/): path starts with `/api/auth/`, per IP, 10 s period, block for 10 s |
| Attack strings, unwanted paths | `$attack` map, path allowlist | 1 to 2 of the 5 [custom rules](https://developers.cloudflare.com/waf/custom-rules/) (no regular expressions on Free) |
| Declared bots | `$bot` map | Custom rule on user agent. [Bot Fight Mode](https://developers.cloudflare.com/bots/get-started/bot-fight-mode/) can be added, but rules cannot exempt anything from it, so the synthetic probe needs an IP Access rule |
| Bot challenge | Proof of work at sign-up | Managed Challenge on `/api/auth/register`, or Turnstile in the form with verification in the API |
| Origin bypass | Loopback only | Cloudflare Tunnel, so the origin has no open port. Then take the client address from `CF-Connecting-IP`, trusting only the tunnel (`set_real_ip_from`) |

### What these controls stop, and what they do not

| | Stops | Does not stop |
|---|---|---|
| Address limits | One machine sending too much | Many addresses. They also hit schools and offices behind one address, which is why ours are high |
| Account limits | One account copying quickly, whatever its address | A patient account below 120 a minute, or many accounts. They are off while Redis is down. And 100 wrong passwords from ten or more addresses block an account's login for up to 15 minutes, for its owner too |
| User agent rules | Honest or lazy bots. Our own test browser got in by changing one string | Anyone who lies |
| Proof of work | Cheap mass registration | An attacker who pays for CPU, or a bot in a real browser |
| WAF strings | Noise from scanners | Logic flaws such as reading another user's job. Only authorization stops that |
| All of them | | A signed-in person, or their AI agent, reading what that account may read |

## Scraping test

`scripts/security_test.py` loads the page 300 times, reads a job list 300 times in one session, and guesses 60 job IDs.

| | Before | After |
|---|---|---|
| Page loads answered | 300 of 300 at 702/s | 40 of 300 |
| Job list reads answered | 300 of 300 at 453/s | 118 of 300, then blocked for the rest of the minute |
| Guessed job IDs that worked | 0 of 60 | 0 of 60 |
| Noticed | no alert | `AbnormalRequestVolume` and `AuthorizationProbing` fired, see [security-alerts.png](evidence/security-alerts.png) |

At 20 rows a page, one account can still read up to 2,400 of its own rows a minute. That is acceptable because they are its own.

## The question: what can an AI agent or unauthorized user see, access and extract?

1. **What can they see?** Be them. Open the site signed out, then as each role, and record every response, not only the page. Read the bundle as an attacker would. Whatever arrives in a browser counts as published, including what the interface hides. *Here: the attack surface table, bundle check and exposure tests.*
2. **What can they access?** For every endpoint, try nobody, the wrong user and the wrong role, directly against the API. An agent does not need the buttons. Then repeat one layer down with the application's own database role. *Here: 401, 404 and 403 at the API, and empty results or "permission denied" in the database.*
3. **What can they extract?** Multiply what one request returns by how often it may be repeated, by how many accounts are cheap to get. That gives a rate, and the business decides whether it is acceptable. *Here: 20 rows, 120 times a minute, own rows only, and accounts cost computing time.*
4. **What reduces the risk?** In order of value: do not send it (keep prompts and logic on the server), check ownership on every object, give each component the least privilege, limit by account, limit by address, then watch for unusual volume. Bot detection comes last because it is a guess about intent.

An AI browser agent acting for a signed-in user has that user's permissions and looks like them. So the defence is not to recognise the agent but to make sure the account cannot do harm: small permissions, limits per account, an audit trail, and confirmation or a second factor for actions that cost money or cannot be undone. The last one is not built here.

The reverse also matters. Text that users type can carry instructions for an agent or model that reads it later. Here user text is treated as data only: escaped in the output, stored with a length limit, never executed.
