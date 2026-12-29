"""Authentication, authorization, isolation and database least privilege."""
import hashlib
import os
import uuid

import psycopg
import pytest
import redis

from app import cli
from tests.conftest import PASSWORD, solve


def test_session_lifecycle(http, user):
    assert user.get("/api/me").status_code == 200
    assert user.request("POST", "/api/auth/logout").status_code == 204
    assert user.get("/api/me").status_code == 401  # revoked on the server, not just in the browser
    r = http.post("/api/auth/login", json={"email": user.email.upper(), "password": PASSWORD})
    assert r.status_code == 200
    assert "HttpOnly" in r.headers["set-cookie"] and "SameSite=strict" in r.headers["set-cookie"]


def test_login_does_not_reveal_which_part_is_wrong(http, user):
    wrong = http.post("/api/auth/login", json={"email": user.email, "password": "wrong password!"})
    unknown = http.post("/api/auth/login", json={"email": "nobody@example.test", "password": "wrong password!"})
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json()["error"] == unknown.json()["error"]


@pytest.mark.parametrize("path", ["/api/me", "/api/jobs", "/api/credits", f"/api/jobs/{uuid.uuid4()}", "/api/admin/stats"])
def test_anonymous_is_rejected(http, path):
    http.cookies.clear()
    assert http.get(path).status_code == 401


def test_users_cannot_see_each_other(user, other):
    job = user.generate().json()["job_id"]
    missing = other.get(f"/api/jobs/{uuid.uuid4()}")
    for path in (f"/api/jobs/{job}", f"/api/jobs/{job}/result"):
        r = other.get(path)
        assert r.status_code == 404
        assert r.json()["error"] == missing.json()["error"]  # indistinguishable from "does not exist"
    assert other.get("/api/jobs").json()["jobs"] == []
    assert other.get(f"/api/jobs?before={job}").json()["jobs"] == []
    assert all(e["job_id"] != job for e in other.get("/api/credits").json()["entries"])


def test_admin_functions(http, user, other, owner):
    grant = {"email": other.email, "amount": 50, "note": "test grant"}
    assert user.get("/api/admin/stats").status_code == 403
    assert user.request("POST", "/api/admin/credits", json=grant).status_code == 403
    cli.set_role(user.email, "admin")
    assert user.get("/api/admin/stats").json()["credit_mismatches"] == 0
    assert user.request("POST", "/api/admin/credits", json=grant).json()["balance"] == 150
    row = owner.execute("SELECT * FROM audit_log WHERE action = 'credit_grant' AND target = %s", (other.email,)).fetchone()
    assert row["actor"] == user.email and row["request_id"]


def test_role_cannot_be_set_by_the_client(http):
    r = http.post("/api/auth/register", json={"email": "x@example.test", "password": PASSWORD, "role": "admin", **solve(http)})
    assert r.status_code == 422


def test_validation_does_not_echo_input(http, user):
    r = http.post("/api/auth/login", json={"email": "bad", "password": "short-secret"})
    assert r.status_code == 422 and "short-secret" not in r.text
    assert user.generate(product_name="x" * 81).status_code == 422
    assert user.generate(product_name="nul\x00byte").status_code == 422
    assert user.generate(style="'; DROP TABLE jobs").status_code == 422
    assert user.generate("bad key!").status_code == 422


def test_user_text_is_escaped_in_the_result(user, worker_db):
    from app.worker import generate
    job = user.generate(product_name="<script>alert(1)</script>").json()["job_id"]
    generate(job)
    r = user.get(f"/api/jobs/{job}/result")
    assert "<script>" not in r.text and "&lt;script&gt;" in r.text
    assert "sandbox" in r.headers["content-security-policy"]


def test_cross_site_post_is_rejected(user):
    r = user.request("POST", "/api/auth/logout", headers={"Sec-Fetch-Site": "cross-site"})
    assert r.status_code == 403


def test_proprietary_prompt_stays_server_side(user, worker_db):
    from app.worker import generate
    job = user.generate().json()["job_id"]
    generate(job)
    for path in (f"/api/jobs/{job}", f"/api/jobs/{job}/result", "/api/jobs", "/api/me"):
        assert "PROPRIETARY" not in user.get(path).text


def test_signup_needs_a_fresh_proof_of_work(http):
    account = {"email": f"{uuid.uuid4().hex}@example.test", "password": PASSWORD}
    assert http.post("/api/auth/register", json=account).status_code == 422
    c = http.get("/api/auth/challenge").json()
    bad = next(n for n in range(999) if hashlib.sha256(f"{c['nonce']}:{n}".encode()).digest()[0] >> 4)
    r = http.post("/api/auth/register", json={**account, "challenge": c["nonce"], "solution": str(bad)})
    assert r.json()["error"] == "challenge_failed"
    proof = solve(http)
    assert http.post("/api/auth/register", json={**account, **proof}).status_code == 201
    account["email"] = "second-" + account["email"]
    assert http.post("/api/auth/register", json={**account, **proof}).json()["error"] == "challenge_failed"


def test_password_guessing_is_throttled_per_address(http, user):
    def login(password, ip):
        return http.post("/api/auth/login", json={"email": user.email, "password": password},
                         headers={"X-Real-IP": ip}).status_code
    assert [login("wrong password!", "192.0.2.1") for _ in range(12)] == [401] * 10 + [429] * 2
    assert login(PASSWORD, "192.0.2.1") == 429
    assert login(PASSWORD, "192.0.2.2") == 200  # the owner, elsewhere, is not locked out


def test_request_budget_is_per_user(user, other):
    codes = [user.get("/api/me").status_code for _ in range(125)]
    assert codes.count(429) == 5
    assert other.get("/api/me").status_code == 200


# ---------------------------------------------------------------- database layer, bypassing the API code
def as_user(api_db, owner, account):
    uid = owner.execute("SELECT id FROM users WHERE email = %s", (account.email,)).fetchone()["id"]
    api_db.execute("SELECT set_config('app.user_id', %s, false)", (str(uid),))


def test_row_level_security_filters_unfiltered_queries(user, other, api_db, owner):
    job = user.generate().json()["job_id"]
    for table in ("jobs", "credit_accounts", "credit_ledger"):
        assert api_db.execute(f"SELECT * FROM {table}").fetchall() == []  # no user set: nothing
    as_user(api_db, owner, other)
    assert api_db.execute("SELECT * FROM jobs").fetchall() == []
    assert len(api_db.execute("SELECT * FROM credit_accounts").fetchall()) == 1
    as_user(api_db, owner, user)
    assert [str(r["id"]) for r in api_db.execute("SELECT id FROM jobs")] == [job]


@pytest.mark.parametrize("statement", [
    "UPDATE credit_accounts SET balance = 999999",
    "INSERT INTO credit_ledger (user_id, kind, balance_delta, reserved_delta) VALUES (gen_random_uuid(), 'grant', 1, 0)",
    "UPDATE jobs SET status = 'succeeded'",
    "DELETE FROM jobs",
    "UPDATE users SET role = 'admin'",
    "SELECT password_hash FROM users",
    "SELECT * FROM sessions",
    "SELECT * FROM audit_log",
    "SELECT complete_job(gen_random_uuid(), gen_random_uuid())",
    "CREATE TABLE public.x (i int)",
    "SET ROLE app_owner",
])
def test_api_role_is_least_privilege(api_db, statement):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        api_db.execute(statement)


@pytest.mark.parametrize("statement", [
    "SELECT * FROM users", "SELECT * FROM jobs", "SELECT * FROM credit_accounts", "SELECT * FROM login_lookup('a@example.test')",
    "SELECT admin_grant('a@example.test', 1, 'x', 'y')", "SELECT settle_failure(gen_random_uuid(), 'x', false)",
])
def test_worker_role_is_least_privilege(worker_db, statement):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        worker_db.execute(statement)


ADMIN_COMMANDS = ["FLUSHALL", "CONFIG GET *", "ACL LIST", "ACL SETUSER api +@all", "KEYS *", "SCAN 0", "INFO", "SHUTDOWN NOSAVE",
                  "MODULE LIST", "CLIENT LIST", "MONITOR", "SAVE", "REPLICAOF a 1", "PUBLISH a b"]


@pytest.mark.parametrize("command", ADMIN_COMMANDS + [
    "LPUSH generate forged", "DEL generate", "LLEN generate", "HGET unacked x", "GET other", "EVAL return(1) 0"])
def test_redis_api_user_is_least_privilege(command):
    with redis.Redis.from_url(os.environ["REDIS_URL"]) as r, pytest.raises(redis.exceptions.NoPermissionError):
        r.execute_command(*command.split())


@pytest.mark.parametrize("command", ADMIN_COMMANDS + [
    "SET rl:login:a@example.test 0", "DEL rl:login:a@example.test", "GET pow:x", "SET pow:x 1"])
def test_redis_worker_user_is_least_privilege(command):
    with redis.Redis.from_url(os.environ["WORKER_REDIS_URL"]) as r, pytest.raises(redis.exceptions.NoPermissionError):
        r.execute_command(*command.split())


def test_redis_requires_a_login():
    with redis.Redis(host="redis") as r, pytest.raises(redis.exceptions.AuthenticationError):
        r.ping()
