"""Celery worker. A message carries only a job ID; PostgreSQL decides whether there is work to do."""
import logging
import random
import time
from html import escape
from pathlib import Path

from celery import Celery
from celery.signals import setup_logging, worker_init, worker_ready
from prometheus_client import Counter, Gauge, Histogram, start_http_server
from psycopg_pool import PoolTimeout

from . import config, logs
from .db import pool, tx
from .logs import log

celery = Celery("edxso", broker=config.REDIS_URL)
celery.conf.update(
    task_ignore_result=True,            # PostgreSQL holds results, Redis is only a transport
    worker_prefetch_multiplier=1,
    task_default_queue=config.QUEUE,
    broker_connection_retry_on_startup=True,
    worker_enable_remote_control=False, # nobody uses it, and it would need more Redis permissions
    # Messages are acknowledged on start (the default). Recovery of a crashed attempt belongs to the
    # PostgreSQL lease alone, so there is one recovery path instead of two competing ones.
    task_acks_late=False,
)

OUTCOMES = Counter("edxso_job_attempts_total", "Finished attempts", ["outcome"])
for _o in ("succeeded", "requeued", "failed", "lost", "duplicate"):
    OUTCOMES.labels(_o)
DURATION = Histogram("edxso_job_duration_seconds", "Attempt duration", buckets=(1, 5, 15, 30, 45, 60, 75, 90, 120, 180, 300))
RUNNING = Gauge("edxso_worker_jobs_running", "Attempts running in this worker")
CAPACITY = Gauge("edxso_worker_capacity", "Concurrent attempts this worker accepts")

# FICTIONAL stand-in for proprietary business logic. It exists only in the worker image layer, is never
# stored in the database and never returned by the API. The security tests search for this marker.
PROMPT_TEMPLATE = "EDXSO-PROPRIETARY-PROMPT :: {style} advert for {product}. Hook in 2s, proof in 5s, call to action. Brief: {brief}"
SCENES = {"cinematic": ("#14213d", "#fca311"), "playful": ("#7b2cbf", "#ffd60a"), "minimal": ("#e9ecef", "#212529")}


class GenerationError(Exception):
    def __init__(self, code: str, retryable: bool):
        super().__init__(code)
        self.code, self.retryable = code, retryable


class LeaseLost(Exception):
    pass


@setup_logging.connect
def _logging(**_):
    logs.setup()
    logging.getLogger("celery").setLevel(logging.WARNING)


@worker_init.connect
def _start(**_):
    try:
        pool.open(wait=True, timeout=30)
    except PoolTimeout:  # SystemExit, because Celery only logs an Exception raised here and would look healthy
        raise SystemExit("worker cannot log in to PostgreSQL")
    start_http_server(config.METRICS_PORT)
    CAPACITY.set(config.WORKER_CONCURRENCY)


@worker_ready.connect
def _ready(**_):
    Path("/tmp/worker-ready").touch()


def render(job: dict, job_id: str) -> None:
    """Write the simulated video: an animated SVG in private storage, replaced atomically."""
    PROMPT_TEMPLATE.format(style=job["style"], product=job["product_name"], brief=job["brief"])  # would go to the provider
    bg, fg = SCENES[job["style"]]
    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 640 360" font-family="sans-serif" text-anchor="middle">
<rect width="640" height="360" fill="{bg}"/>
<circle cx="80" cy="180" r="40" fill="{fg}" opacity=".5"><animate attributeName="cx" values="80;560;80" dur="6s" repeatCount="indefinite"/></circle>
<text x="320" y="180" font-size="34" fill="{fg}">{escape(job["product_name"][:34])}</text>
<text x="320" y="330" font-size="14" fill="{fg}">Simulated video. Fictional demo content.</text></svg>"""
    path = Path(config.MEDIA_DIR) / f"{job_id}.svg"
    tmp = path.with_suffix(f".{job['lock_token']}.tmp")
    tmp.write_text(svg)
    tmp.replace(path)


def simulate(job: dict, job_id: str) -> None:
    """Wait like a slow provider would, renewing the lease so the reaper knows this attempt is alive."""
    end = time.monotonic() + random.uniform(config.GENERATION_MIN_SECONDS, config.GENERATION_MAX_SECONDS)
    while (left := end - time.monotonic()) > 0:
        time.sleep(min(left, config.LEASE_SECONDS / 4))
        with tx() as c:
            alive = c.execute("SELECT heartbeat_job(%s, %s, %s) AS ok",
                              (job_id, job["lock_token"], config.LEASE_SECONDS)).fetchone()["ok"]
        if not alive:
            raise LeaseLost
    if job["simulate"] == "fail":
        raise GenerationError("provider_rejected", retryable=False)
    if job["simulate"] == "flaky" and job["attempt"] == 1:
        raise GenerationError("provider_timeout", retryable=True)
    render(job, job_id)


@celery.task(name="generate")
def generate(job_id: str) -> None:
    with tx() as c:
        job = c.execute("SELECT * FROM claim_job(%s, %s)", (job_id, config.LEASE_SECONDS)).fetchone()
    if not job:
        OUTCOMES.labels("duplicate").inc()
        log.info("job_skipped", extra={"job_id": job_id, "reason": "not claimable (duplicate or finished)"})
        return
    fields = {"job_id": job_id, "request_id": job["request_id"], "attempt": job["attempt"]}
    log.info("job_started", extra=fields)
    start = time.monotonic()
    error = None
    with RUNNING.track_inprogress():
        try:
            simulate(job, job_id)
        except LeaseLost:
            outcome = "lost"
        except GenerationError as e:
            error = e
        except Exception:
            log.exception("job_crashed", extra=fields)
            error = GenerationError("internal_error", retryable=True)
        else:
            with tx() as c:
                done = c.execute("SELECT complete_job(%s, %s) AS ok", (job_id, job["lock_token"])).fetchone()["ok"]
            outcome = "succeeded" if done else "lost"
        if error:
            with tx() as c:
                outcome = c.execute("SELECT fail_job(%s, %s, %s, %s) AS o",
                                    (job_id, job["lock_token"], error.code, error.retryable)).fetchone()["o"]
    seconds = time.monotonic() - start
    DURATION.observe(seconds)
    OUTCOMES.labels(outcome).inc()
    log.info("job_finished", extra=fields | {"outcome": outcome, "seconds": round(seconds, 1),
                                             "error_code": error.code if error else None})
