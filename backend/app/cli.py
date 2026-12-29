"""Owner-level maintenance commands, run in the one-shot "migrate" container.

    python -m app.cli migrate
    python -m app.cli set-role someone@example.test admin
    python -m app.cli seed-loadtest 50
"""
import json
import os
import subprocess
import sys

import psycopg
from argon2 import PasswordHasher
from psycopg import sql

URL = os.environ.get("MIGRATION_DATABASE_URL", "")


def migrate() -> None:
    with psycopg.connect(URL) as c:
        c.execute("SELECT pg_advisory_xact_lock(4242)")
        roles = {r[0] for r in c.execute("SELECT rolname FROM pg_roles")}
        if "app_owner" not in roles:
            c.execute("CREATE ROLE app_owner NOLOGIN")
        # Re-applied on every deploy, so changing a password in .env rotates it.
        for role, env in (("edxso_api", "API_DB_PASSWORD"), ("edxso_worker", "WORKER_DB_PASSWORD")):
            if role not in roles:
                c.execute(sql.SQL("CREATE ROLE {} LOGIN").format(sql.Identifier(role)))
            c.execute(sql.SQL("ALTER ROLE {} PASSWORD {}").format(sql.Identifier(role), sql.Literal(os.environ[env])))
            c.execute(sql.SQL("ALTER ROLE {} SET statement_timeout = '5s'").format(sql.Identifier(role)))
        db = sql.Identifier(c.info.dbname)
        c.execute(sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(db))
        c.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO edxso_api, edxso_worker").format(db))
        c.execute("REVOKE ALL ON SCHEMA public FROM PUBLIC")
        c.execute("CREATE SCHEMA IF NOT EXISTS app AUTHORIZATION app_owner")
    subprocess.run(["alembic", "upgrade", "head"], check=True)
    if os.environ.get("PROBE_EMAIL"):
        ensure_user(os.environ["PROBE_EMAIL"], os.environ["PROBE_PASSWORD"], 5000)
    print("migrations applied")


def connect() -> psycopg.Connection:
    return psycopg.connect(URL, options="-c search_path=app")


def ensure_user(email: str, password: str, credits: int) -> None:
    """Create a synthetic user if missing, reset its password, and top its balance up to `credits`."""
    with connect() as c:
        password_hash = PasswordHasher(time_cost=2, memory_cost=19456, parallelism=1).hash(password)
        if not c.execute("UPDATE users SET password_hash = %s WHERE email = %s RETURNING id", (password_hash, email)).fetchone():
            c.execute("SELECT register_user(%s, %s)", (email, password_hash))
        user_id, missing = c.execute("""SELECT user_id, %s - (balance - reserved) FROM credit_accounts
            WHERE user_id = (SELECT id FROM users WHERE email = %s) FOR UPDATE""", (credits, email)).fetchone()
        if missing > 0:
            c.execute("UPDATE credit_accounts SET balance = balance + %s WHERE user_id = %s", (missing, user_id))
            c.execute("""INSERT INTO credit_ledger (user_id, kind, balance_delta, reserved_delta, note)
                         VALUES (%s, 'grant', %s, 0, 'synthetic account top-up')""", (user_id, missing))


def set_role(email: str, role: str) -> None:
    with connect() as c:
        if not c.execute("UPDATE users SET role = %s WHERE email = %s RETURNING 1", (role, email)).fetchone():
            sys.exit(f"no such user: {email}")
        c.execute("INSERT INTO audit_log (actor, action, target, detail) VALUES ('cli', 'set_role', %s, %s)",
                  (email, json.dumps({"role": role})))
    print(f"{email} is now {role}")


def seed_loadtest(count: int) -> None:
    for i in range(1, count + 1):
        ensure_user(f"load{i:02d}@example.test", os.environ["LOADTEST_PASSWORD"], 1000)
    print(f"{count} fictional load-test users ready")


if __name__ == "__main__":
    match sys.argv[1:]:
        case ["migrate"]:
            migrate()
        case ["set-role", email, ("user" | "admin") as role]:
            set_role(email.lower(), role)
        case ["seed-loadtest", count]:
            seed_loadtest(int(count))
        case _:
            sys.exit(__doc__)
