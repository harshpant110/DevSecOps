"""All runtime configuration. Values come from the environment; nothing here is a secret."""
import os


def _int(name: str, default: int) -> int:
    return int(os.environ.get(name, default))


DATABASE_URL = os.environ.get("DATABASE_URL", "")
REDIS_URL = os.environ.get("REDIS_URL", "")
VERSION = os.environ.get("APP_VERSION", "dev")

JOB_COST = _int("JOB_COST", 10)
MAX_ACTIVE_JOBS = _int("MAX_ACTIVE_JOBS", 5)
SESSION_TTL_SECONDS = _int("SESSION_TTL_SECONDS", 8 * 3600)
COOKIE_SECURE = os.environ.get("COOKIE_SECURE", "true").lower() == "true"
# Per signed-in user. The dashboard needs about 60 a minute with videos in progress.
USER_REQUESTS_PER_MINUTE = _int("USER_REQUESTS_PER_MINUTE", 120)
# Sign-up proof of work: about 2^bits SHA-256 hashes, a second or so in a browser.
POW_BITS = _int("POW_BITS", 16)
# Lets a request choose a simulated outcome ("flaky", "fail"). Demo and test only.
ALLOW_SIMULATED_FAILURES = os.environ.get("ALLOW_SIMULATED_FAILURES", "false").lower() == "true"
DB_POOL_SIZE = _int("DB_POOL_SIZE", 5)

GENERATION_MIN_SECONDS = _int("GENERATION_MIN_SECONDS", 30)
GENERATION_MAX_SECONDS = _int("GENERATION_MAX_SECONDS", 90)
WORKER_CONCURRENCY = _int("WORKER_CONCURRENCY", 4)
LEASE_SECONDS = _int("LEASE_SECONDS", 60)
MAX_QUEUED_SECONDS = _int("MAX_QUEUED_SECONDS", 6 * 3600)
MEDIA_DIR = os.environ.get("MEDIA_DIR", "/media")
QUEUE = "generate"
METRICS_PORT = _int("METRICS_PORT", 9100)
