"""Public HTTP API. Reachable only through the edge proxy; see docs/ARCHITECTURE.md."""
import hashlib
import json
import secrets
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID, uuid4

import psycopg
import redis
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from . import config, logs
from .db import pool, tx
from .logs import log

logs.setup()
# OWASP's argon2id minimum. Each hash holds 19 MiB, so the number computed at once is capped: without the
# cap, 50 simultaneous logins exhausted the container's memory and killed the API (finding F-01).
hasher = PasswordHasher(time_cost=2, memory_cost=19456, parallelism=1)
hash_slots = threading.BoundedSemaphore(4)
DUMMY_HASH = hasher.hash(secrets.token_hex())
kv = redis.Redis.from_url(config.REDIS_URL, socket_timeout=1, socket_connect_timeout=1)

REQUESTS = Counter("edxso_http_requests_total", "HTTP requests", ["method", "route", "status"])
LATENCY = Histogram("edxso_http_request_duration_seconds", "HTTP latency", ["method", "route"],
                    buckets=(.005, .01, .025, .05, .1, .25, .5, 1, 2.5, 5, 10))
SIGNUPS = Counter("edxso_signups_total", "Accounts registered")
JOBS_CREATED = Counter("edxso_jobs_created_total", "New jobs accepted (idempotent replays excluded)")
AUTH_FAILURES = Counter("edxso_auth_failures_total", "Failed logins")
ACCESS_DENIED = Counter("edxso_access_denied_total", "Authorization denials", ["reason"])
RATE_LIMITED = Counter("edxso_rate_limited_total", "Requests rejected by an application limit", ["scope"])
ADMIN_ACTIONS = Counter("edxso_admin_actions_total", "Privileged actions", ["action"])
for _r in ("no_session", "not_admin", "job_not_visible"):
    ACCESS_DENIED.labels(_r)
ADMIN_ACTIONS.labels("credit_grant")
for _r in ("user", "login"):
    RATE_LIMITED.labels(_r)


@asynccontextmanager
async def lifespan(_: FastAPI):
    pool.open()
    yield
    pool.close()


app = FastAPI(title="EDXSO demo studio (fictional)", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def observe(request: Request, call_next):
    # The edge always overwrites X-Request-ID, so a client cannot choose it.
    request.state.request_id = request.headers.get("x-request-id") or uuid4().hex
    start = time.perf_counter()
    status = 500
    try:
        if request.method not in ("GET", "HEAD") and request.headers.get("sec-fetch-site") in ("cross-site", "same-site"):
            response = JSONResponse({"error": "cross_site_request"}, 403)
        else:
            response = await call_next(request)
        status = response.status_code
        response.headers["X-Request-ID"] = request.state.request_id
        response.headers["Cache-Control"] = "no-store"
        return response
    except Exception:
        log.exception("unhandled_error", extra={"request_id": request.state.request_id})
        return JSONResponse({"error": "internal_error", "request_id": request.state.request_id}, 500)
    finally:
        route = getattr(request.scope.get("route"), "path", "unmatched")
        elapsed = time.perf_counter() - start
        if route not in ("/metrics", "/healthz", "/readyz"):
            REQUESTS.labels(request.method, route, status).inc()
            LATENCY.labels(request.method, route).observe(elapsed)
            log.info("http_request", extra={
                "request_id": request.state.request_id, "method": request.method, "route": route, "status": status,
                "ms": round(elapsed * 1000, 1), "client_ip": client_ip(request),
                "user_id": getattr(request.state, "user_id", None), "job_id": getattr(request.state, "job_id", None)})


@app.exception_handler(HTTPException)
async def http_error(request: Request, exc: HTTPException):
    return JSONResponse({"error": exc.detail, "request_id": request.state.request_id}, exc.status_code, exc.headers)


@app.exception_handler(RequestValidationError)
async def invalid(request: Request, exc: RequestValidationError):
    # Field names only: echoing values back would put passwords in responses and logs.
    fields = sorted({".".join(str(p) for p in e["loc"][1:]) for e in exc.errors()})
    return JSONResponse({"error": "invalid_request", "fields": fields, "request_id": request.state.request_id}, 422)


# Errors raised by name inside the database functions.
DB_ERRORS = {"idempotency_conflict": 409, "too_many_active_jobs": 429, "insufficient_credits": 402,
             "forbidden": 403, "unknown_user": 404, "invalid_amount": 422}


@app.exception_handler(psycopg.errors.RaiseException)
async def db_rule(request: Request, exc: psycopg.errors.RaiseException):
    code = exc.diag.message_primary or ""
    if code not in DB_ERRORS:
        raise exc
    return JSONResponse({"error": code, "request_id": request.state.request_id}, DB_ERRORS[code])


def client_ip(request: Request) -> str:
    return request.headers.get("x-real-ip") or (request.client.host if request.client else "unknown")


# ------------------------------------------------------------------ abuse protection
def limit(scope: str, key: str, maximum: int, seconds: int) -> None:
    """Fixed-window counter in Redis. The edge limits by address; this limits by account."""
    try:
        with kv.pipeline() as p:
            count = p.incr(f"rl:{key}").expire(f"rl:{key}", seconds, nx=True).execute()[0]
    except redis.RedisError:
        # Fail open: the edge limits still apply, and losing Redis should not lock everyone out.
        log.error("rate_limit_unavailable", extra={"scope": scope})
        return
    if count > maximum:
        RATE_LIMITED.labels(scope).inc()
        raise HTTPException(429, "rate_limited", {"Retry-After": str(seconds)})


def spend_challenge(nonce: str, solution: str) -> None:
    """Accept a proof of work once. Fails closed: without Redis there are no sign-ups."""
    try:
        known = kv.getdel(f"pow:{nonce}")
    except redis.RedisError:
        raise HTTPException(503, "signup_unavailable")
    digest = hashlib.sha256(f"{nonce}:{solution}".encode()).digest()
    if not known or int.from_bytes(digest) >> (256 - config.POW_BITS):
        raise HTTPException(422, "challenge_failed")


# ------------------------------------------------------------------ sessions
def _digest(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


def current_user(request: Request) -> dict:
    token = request.cookies.get("session")
    if token:
        with tx() as c:
            user = c.execute("SELECT * FROM session_user_info(%s)", (_digest(token),)).fetchone()
        if user:
            request.state.user_id = user["id"]
            limit("user", f"user:{user['id']}", config.USER_REQUESTS_PER_MINUTE, 60)
            return user
    ACCESS_DENIED.labels("no_session").inc()
    raise HTTPException(401, "not_authenticated")


def admin_user(user: Annotated[dict, Depends(current_user)]) -> dict:
    if user["role"] != "admin":
        ACCESS_DENIED.labels("not_admin").inc()
        raise HTTPException(403, "forbidden")
    return user


User = Annotated[dict, Depends(current_user)]
Admin = Annotated[dict, Depends(admin_user)]


def start_session(response: Response, user_id: UUID) -> None:
    token = secrets.token_urlsafe(32)
    with tx() as c:
        c.execute("SELECT create_session(%s, %s, %s)", (user_id, _digest(token), config.SESSION_TTL_SECONDS))
    response.set_cookie("session", token, max_age=config.SESSION_TTL_SECONDS, httponly=True,
                        secure=config.COOKIE_SECURE, samesite="strict", path="/api")


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


# No NUL or control characters: PostgreSQL rejects NUL, and the rest only serves log or markup tricks.
Text = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[^\x00-\x08\x0b-\x1f\x7f]*$")]
Email = Annotated[str, StringConstraints(strip_whitespace=True, to_lower=True, max_length=254,
                                         pattern=r"^[^@\s\x00-\x1f]+@[^@\s\x00-\x1f]+\.[^@\s\x00-\x1f]+$")]


class Credentials(Body):
    email: Email
    password: str = Field(min_length=12, max_length=128)


class Registration(Credentials):
    challenge: str = Field(max_length=64)
    solution: str = Field(max_length=32)


@app.get("/api/auth/challenge")
def challenge():
    nonce = secrets.token_urlsafe(16)
    try:
        kv.set(f"pow:{nonce}", 1, ex=300)
    except redis.RedisError:
        raise HTTPException(503, "signup_unavailable")
    return {"nonce": nonce, "bits": config.POW_BITS}


@app.post("/api/auth/register", status_code=201)
def register(body: Registration, request: Request, response: Response):
    spend_challenge(body.challenge, body.solution)
    with hash_slots:
        password_hash = hasher.hash(body.password)
    try:
        with tx() as c:
            user_id = c.execute("SELECT register_user(%s, %s) AS id", (body.email, password_hash)).fetchone()["id"]
    except psycopg.errors.UniqueViolation:
        raise HTTPException(409, "email_taken")
    SIGNUPS.inc()
    log.info("signup", extra={"request_id": request.state.request_id, "user_id": user_id})
    start_session(response, user_id)
    return {"email": body.email}


@app.post("/api/auth/login")
def login(body: Credentials, request: Request, response: Response):
    # Per account and address first, so a stranger cannot lock the owner out cheaply; then per account overall.
    pair = f"login:{body.email}:{client_ip(request)}"
    limit("login", pair, 10, 900)
    limit("login", f"login:{body.email}", 100, 900)
    with tx() as c:
        row = c.execute("SELECT * FROM login_lookup(%s)", (body.email,)).fetchone()
    try:
        # Unknown accounts cost the same time as known ones.
        with hash_slots:
            hasher.verify(row["password_hash"] if row else DUMMY_HASH, body.password)
    except VerifyMismatchError:
        row = None
    if not row:
        AUTH_FAILURES.inc()
        log.warning("login_failed", extra={"request_id": request.state.request_id, "client_ip": client_ip(request)})
        raise HTTPException(401, "invalid_credentials")
    try:
        kv.delete(f"rl:{pair}", f"rl:login:{body.email}")
    except redis.RedisError:
        pass  # the counters expire on their own
    start_session(response, row["id"])
    return {"email": body.email}


@app.post("/api/auth/logout", status_code=204)
def logout(request: Request, response: Response):
    with tx() as c:
        c.execute("SELECT delete_session(%s)", (_digest(request.cookies.get("session", "")),))
    response.delete_cookie("session", path="/api")


@app.get("/api/me")
def me(user: User):
    with tx(user["id"]) as c:
        acct = c.execute("SELECT balance, reserved, balance - reserved AS available FROM credit_accounts").fetchone()
    return {"email": user["email"], "role": user["role"], "job_cost": config.JOB_COST,
            "can_simulate": config.ALLOW_SIMULATED_FAILURES, **acct}


# ------------------------------------------------------------------ jobs
class GenerateRequest(Body):
    product_name: Text = Field(min_length=1, max_length=80)
    brief: Text = Field(default="", max_length=500)
    style: Literal["cinematic", "playful", "minimal"] = "cinematic"
    simulate: Literal["success", "flaky", "fail"] = "success"


JOB_COLUMNS = """id, product_name, brief, style, status, cost, attempts, max_attempts, error_code,
                 created_at, started_at, finished_at"""


@app.post("/api/generate", status_code=202)
def generate(body: GenerateRequest, request: Request, response: Response, user: User,
             idempotency_key: Annotated[str, Header(pattern=r"^[A-Za-z0-9_-]{8,100}$")]):
    if body.simulate != "success" and not config.ALLOW_SIMULATED_FAILURES:
        raise HTTPException(422, "simulation_disabled")
    digest = hashlib.sha256(json.dumps(body.model_dump(), sort_keys=True).encode()).hexdigest()
    with tx(user["id"]) as c:
        row = c.execute("SELECT * FROM submit_job(%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                        (idempotency_key, digest, body.product_name, body.brief, body.style, body.simulate,
                         config.JOB_COST, config.MAX_ACTIVE_JOBS, request.state.request_id)).fetchone()
        job = c.execute("SELECT status FROM jobs WHERE id = %s", (row["job_id"],)).fetchone()
    request.state.job_id = row["job_id"]
    if row["created"]:
        JOBS_CREATED.inc()
    else:
        response.status_code = 200
    # Nothing is published here. The dispatcher moves committed jobs to the queue (outbox pattern).
    return {"job_id": row["job_id"], "status": job["status"], "replayed": not row["created"]}


@app.get("/api/jobs")
def list_jobs(user: User, limit: Annotated[int, Query(ge=1, le=20)] = 20, before: UUID | None = None):
    with tx(user["id"]) as c:
        jobs = c.execute(f"""SELECT {JOB_COLUMNS} FROM jobs
            WHERE %(before)s::uuid IS NULL
               OR (created_at, id) < (SELECT created_at, id FROM jobs WHERE id = %(before)s)
            ORDER BY created_at DESC, id DESC LIMIT %(limit)s""", {"before": before, "limit": limit}).fetchall()
    return {"jobs": jobs, "next": jobs[-1]["id"] if len(jobs) == limit else None}


def visible_job(job_id: UUID, request: Request, user: User) -> dict:
    """Object-level authorization: another user's job looks exactly like a missing one."""
    request.state.job_id = job_id
    with tx(user["id"]) as c:
        # The explicit user_id filter and row level security are independent layers.
        job = c.execute(f"SELECT {JOB_COLUMNS} FROM jobs WHERE id = %s AND user_id = %s", (job_id, user["id"])).fetchone()
    if not job:
        ACCESS_DENIED.labels("job_not_visible").inc()
        raise HTTPException(404, "job_not_found")
    return job


VisibleJob = Annotated[dict, Depends(visible_job)]


@app.get("/api/jobs/{job_id}")
def get_job(job: VisibleJob):
    return job


@app.get("/api/jobs/{job_id}/result")
def get_result(job: VisibleJob):
    path = Path(config.MEDIA_DIR) / f"{job['id']}.svg"
    if job["status"] != "succeeded" or not path.is_file():
        raise HTTPException(404, "result_not_ready")
    # The file contains user text. The sandbox stops scripts if it is opened as a page.
    return FileResponse(path, media_type="image/svg+xml",
                        headers={"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox"})


@app.get("/api/credits")
def credits(user: User):
    with tx(user["id"]) as c:
        rows = c.execute("""SELECT id, job_id, kind, balance_delta, reserved_delta, note, created_at
                            FROM credit_ledger ORDER BY id DESC LIMIT 50""").fetchall()
    return {"entries": rows}


# ------------------------------------------------------------------ admin
class GrantRequest(Body):
    email: Email
    amount: int = Field(ge=1, le=10000)
    note: Text = Field(min_length=3, max_length=200)


@app.get("/api/admin/stats")
def admin_stats(user: Admin):
    with tx(user["id"]) as c:
        return c.execute("SELECT admin_stats() AS s").fetchone()["s"]


@app.post("/api/admin/credits")
def admin_grant(body: GrantRequest, request: Request, user: Admin):
    with tx(user["id"]) as c:
        balance = c.execute("SELECT admin_grant(%s, %s, %s, %s) AS b",
                            (body.email, body.amount, body.note, request.state.request_id)).fetchone()["b"]
    ADMIN_ACTIONS.labels("credit_grant").inc()
    log.warning("admin_action", extra={"request_id": request.state.request_id, "action": "credit_grant",
                                       "user_id": user["id"], "amount": body.amount})
    return {"email": body.email, "balance": balance}


# ------------------------------------------------------------------ internal (never proxied by the edge)
@app.get("/healthz")
def healthz():
    return {"ok": True, "version": config.VERSION}


@app.get("/readyz")
def readyz():
    checks = {"database": True, "redis": True}
    try:
        with tx() as c:
            c.execute("SELECT 1")
    except psycopg.Error:
        checks["database"] = False
    try:
        kv.ping()
    except redis.RedisError:
        checks["redis"] = False
    return JSONResponse(checks, 200 if all(checks.values()) else 503)


@app.get("/metrics")
def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
