# Contributing

Project owner: Harsh Pant.

## Engineering

- Correctness, security and maintainability come before features. Keep modules separate and changes focused.
- Configuration comes from environment variables. New ones go into `.env.example` with a placeholder.
- Test a change before calling it done, and record actual results. Never invent test results, findings or monitoring evidence.
- Document what is incomplete or not verified.
- Keep existing database data and Docker volumes. Ask the owner before anything destructive.

## Security requirements

- No secrets, credentials or real customer data in Git. Use fictional users and data only.
- Every endpoint needs authentication, a role check where it applies, and an ownership check on each object. One user must never see another's data.
- Credits are reserved first and settled once. A retry must never charge twice.
- Public endpoints need rate limits and strict input validation.
- Secrets, prompts and business logic stay on the server. Everything in the frontend is public.
- Test only this application, never EDXSO production systems.

How these are met: [Security](docs/SECURITY.md) and [Architecture](docs/ARCHITECTURE.md).

## Commits

- Work on `main`. Pushing and publishing need the owner's approval. Never force-push or rewrite published history.
- Commits carry the owner's Git identity, without AI co-author trailers. AI assistance is stated in [AI disclosure](docs/AI_DISCLOSURE.md).
- Before committing, run `scripts/test.sh` and `scripts/scan.sh`.
