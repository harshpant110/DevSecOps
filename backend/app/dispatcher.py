"""Moves committed jobs to the queue, recovers abandoned ones, exports queue and database metrics.

Safe to run more than once: every query uses SKIP LOCKED and every message may be delivered twice.
"""
import time

import psycopg
import redis
from kombu.exceptions import OperationalError
from prometheus_client import Counter, Gauge, start_http_server

from . import config, logs
from .db import pool, tx
from .logs import log
from .worker import generate

kv = redis.Redis.from_url(config.REDIS_URL, socket_timeout=2, socket_connect_timeout=2)

DB_UP = Gauge("edxso_database_up", "1 when the last database check succeeded")
REDIS_UP = Gauge("edxso_redis_up", "1 when the last Redis check succeeded")
QUEUE_LENGTH = Gauge("edxso_queue_length", "Messages waiting in Redis")
JOBS = Gauge("edxso_jobs", "Jobs by status (from PostgreSQL)", ["status"])
OLDEST = Gauge("edxso_oldest_queued_job_seconds", "Age of the oldest queued job")
MISMATCHES = Gauge("edxso_credit_mismatches", "Accounts whose balance differs from their ledger")
CONNECTIONS = Gauge("edxso_database_connections", "Open connections to the database")
DISPATCHED = Counter("edxso_jobs_dispatched_total", "Messages published")
RECOVERED = Counter("edxso_jobs_recovered_total", "Abandoned jobs handled by the reaper", ["reason", "outcome"])


def recover() -> None:
    with tx() as c:
        rows = c.execute("SELECT * FROM reap_jobs(%s)", (config.MAX_QUEUED_SECONDS,)).fetchall()
    for r in rows:
        RECOVERED.labels(r["reason"], r["outcome"]).inc()
        log.warning("job_recovered", extra=r)


def dispatch() -> None:
    empty = kv.llen(config.QUEUE) == 0
    with tx() as c:  # publish first, commit second: a failed publish leaves the job undispatched
        for r in c.execute("SELECT * FROM take_due_jobs(%s, 100)", (empty,)).fetchall():
            generate.apply_async((str(r["job_id"]),), retry=False)
            DISPATCHED.inc()
            log.info("job_dispatched", extra=r)


def observe() -> None:
    with tx() as c:
        s = c.execute("SELECT ops_stats() AS s").fetchone()["s"]
    for status in ("queued", "running", "succeeded", "failed"):
        JOBS.labels(status).set(s[status])
    OLDEST.set(s["oldest_queued_seconds"])
    MISMATCHES.set(s["credit_mismatches"])
    CONNECTIONS.set(s["db_connections"])
    DB_UP.set(1)
    QUEUE_LENGTH.set(kv.llen(config.QUEUE))
    REDIS_UP.set(1)


def tick(n: int) -> None:
    for step, every in ((recover, 5), (dispatch, 1), (observe, 5)):
        if n % every:
            continue
        try:
            step()
        except (redis.RedisError, OperationalError) as e:
            REDIS_UP.set(0)
            log.error("redis_unavailable", extra={"step": step.__name__, "error": str(e)})
        except psycopg.Error as e:
            DB_UP.set(0)
            log.error("database_unavailable", extra={"step": step.__name__, "error": str(e)})


if __name__ == "__main__":
    logs.setup()
    pool.open()
    start_http_server(config.METRICS_PORT)
    n = 0
    while True:
        tick(n)
        n += 1
        time.sleep(1)
