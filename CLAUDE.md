# EDXSO DevSecOps Project Instructions

## Project Objective
Build a production-oriented AI Advertisement Video Generation Platform
for the EDXSO DevSecOps & Product Security Intern Assignment 1.

## Technology Stack
- React + Vite
- Python + FastAPI
- PostgreSQL
- Redis + Celery
- Docker + Docker Compose
- Nginx
- Prometheus + Grafana
- k6
- GitHub Actions
- Gitleaks, Trivy and Dependabot

## Engineering Standards
- Prioritize correctness, security and maintainability.
- Follow modular architecture and clean coding practices.
- Use environment variables for configuration.
- Never commit secrets, credentials or real customer data.
- Use synthetic test data.
- Preserve existing database data and Docker volumes.
- Do not perform destructive operations without approval.
- Test changes before declaring them complete.
- Never fabricate test results, security findings or monitoring evidence.
- Document incomplete functionality honestly.

## Security Requirements
- Implement authentication and role-based authorization.
- Enforce object-level authorization.
- Prevent cross-user data access.
- Implement safe credit reservation and reconciliation.
- Ensure retries cannot double-charge users.
- Apply rate limiting and appropriate API protections.
- Keep proprietary business logic and secrets server-side.
- Never test EDXSO production systems.

## Git Contribution Policy

The repository owner is Harsh Pant.

Required Git identity:
- Author: Harsh Pant
- Email: pantharsh11hp@gmail.com

Rules:
1. All commits must use the configured repository owner's Git identity.
2. Never use Claude, Anthropic, AI Assistant or another AI identity
   as the Git author or committer.
3. Never add AI Co-authored-by trailers or AI attribution trailers.
4. Never change the configured Git identity.
5. Verify author and committer before pushing.
6. Work on feature branches rather than directly on main.
7. Never force-push.
8. Never push to main without explicit approval.
9. Do not amend or rewrite existing commits without approval.
10. AI assistance must still be disclosed in project documentation
    as required by the assignment.

Before committing, verify:
git config user.name
git config user.email

After committing, verify:
git log -1 --format=fuller

## Workflow
- Understand requirements before implementation.
- Propose architecture before major changes.
- Implement incrementally.
- Run relevant tests.
- Review security implications.
- Report actual verification results.
- Explain important technical decisions.
- Request approval before consequential Git operations.
