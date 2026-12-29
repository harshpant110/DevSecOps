import hashlib
import os
import uuid

import psycopg
import pytest
import redis
from fastapi.testclient import TestClient
from psycopg.rows import dict_row

from app import cli, worker
from app.main import app


@pytest.fixture(scope="session", autouse=True)
def migrated():
    cli.migrate()
    cli.migrate()  # must be repeatable: it runs on every deployment


@pytest.fixture(autouse=True)
def clean_redis():
    with redis.Redis.from_url(os.environ["ADMIN_REDIS_URL"]) as admin:
        admin.flushdb()


def connect(url_env: str) -> psycopg.Connection:
    return psycopg.connect(os.environ[url_env], row_factory=dict_row, options="-c search_path=app", autocommit=True)


@pytest.fixture
def owner():
    with connect("MIGRATION_DATABASE_URL") as c:
        yield c


@pytest.fixture
def api_db():
    with connect("DATABASE_URL") as c:
        yield c


@pytest.fixture
def worker_db(monkeypatch):
    """A worker-role connection, also used by the Celery task body."""
    from contextlib import contextmanager
    with connect("WORKER_DATABASE_URL") as c:
        @contextmanager
        def worker_tx():
            with c.transaction():
                yield c
        monkeypatch.setattr(worker, "tx", worker_tx)
        yield c


@pytest.fixture(scope="session")
def http():
    with TestClient(app) as c:
        yield c


PASSWORD = "correct horse battery"


class Account:
    def __init__(self, http):
        self.email = f"u{uuid.uuid4().hex[:12]}@example.test"
        http.cookies.clear()
        register(http, self.email)
        self.cookies = {"session": http.cookies["session"]}
        self.http = http
        http.cookies.clear()

    def request(self, method, path, **kw):
        self.http.cookies.clear()
        headers = {"Cookie": f"session={self.cookies['session']}", **kw.pop("headers", {})}
        return self.http.request(method, path, headers=headers, **kw)

    def get(self, path):
        return self.request("GET", path)

    def generate(self, key=None, **body):
        return self.request("POST", "/api/generate", json={"product_name": "Nimbus Lunchbox", **body},
                            headers={"Idempotency-Key": key or uuid.uuid4().hex})

    def credits(self):
        me = self.get("/api/me").json()
        return me["balance"], me["reserved"]

    def job(self, job_id):
        return self.get(f"/api/jobs/{job_id}").json()


def solve(http):
    c = http.get("/api/auth/challenge").json()
    n = 0
    while int.from_bytes(hashlib.sha256(f"{c['nonce']}:{n}".encode()).digest()) >> (256 - c["bits"]):
        n += 1
    return {"challenge": c["nonce"], "solution": str(n)}


def register(http, email, password=PASSWORD):
    r = http.post("/api/auth/register", json={"email": email, "password": password, **solve(http)})
    assert r.status_code == 201, r.text


@pytest.fixture
def user(http):
    return Account(http)


@pytest.fixture
def other(http):
    return Account(http)
