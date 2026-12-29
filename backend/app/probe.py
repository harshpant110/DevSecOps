"""Synthetic user journey, run from outside the trust boundary.

It reads the API address from the page that is actually deployed, as a browser would, then logs in and
submits a job. A frontend built with the wrong API address therefore fails here within one interval.

The submission reuses one idempotency key per day: every run exercises the full accept path, and only the
first run of a day creates a job.

    python -m app.probe          loop and export metrics
    python -m app.probe --once   exit 0 or 1 (deployment smoke test)
"""
import http.cookiejar
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import date
from urllib.parse import urljoin

from prometheus_client import Gauge, start_http_server

from . import config, logs
from .logs import log

URL = os.environ.get("PROBE_URL", "http://edge:8080/")
INTERVAL = int(os.environ.get("PROBE_INTERVAL_SECONDS", 30))
STEPS = ("page", "login", "generate", "status")
OK = Gauge("edxso_probe_success", "1 when the last synthetic journey succeeded")
STEP_FAILED = Gauge("edxso_probe_step_failed", "1 for the step that failed in the last journey", ["step"])
LAST_OK = Gauge("edxso_probe_last_success_timestamp_seconds", "Time of the last successful journey")
SECONDS = Gauge("edxso_probe_duration_seconds", "Duration of the last journey")

opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))


def call(url: str, body: dict | None = None, **headers: str) -> bytes:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data, {"User-Agent": "edxso-probe/1", "Content-Type": "application/json", **headers})
    with opener.open(req, timeout=10) as r:
        return r.read()


def journey() -> tuple[str, str] | None:
    """Return None on success, or (failed step, reason)."""
    step = "page"
    try:
        found = re.search(r'<meta name="api-base" content="([^"]+)"', call(URL).decode())
        if not found:
            return step, "no api-base in page"
        api = urljoin(URL, found[1])
        step = "generate"
        body = {"product_name": "Synthetic probe", "brief": "Fictional monitoring job"}
        key = {"Idempotency-Key": f"probe-{date.today()}"}
        try:
            job = call(f"{api}/generate", body, **key)
        except urllib.error.HTTPError as e:
            if e.code != 401:
                raise
            step = "login"
            call(f"{api}/auth/login", {"email": os.environ["PROBE_EMAIL"], "password": os.environ["PROBE_PASSWORD"]})
            step = "generate"
            job = call(f"{api}/generate", body, **key)
        step = "status"
        call(f"{api}/jobs/{json.loads(job)['job_id']}")
    except (OSError, ValueError, KeyError) as e:  # URLError and HTTPError are OSErrors
        return step, f"{type(e).__name__}: {e}"
    return None


def run() -> bool:
    start = time.monotonic()
    failure = journey()
    SECONDS.set(time.monotonic() - start)
    OK.set(failure is None)
    for s in STEPS:
        STEP_FAILED.labels(s).set(bool(failure) and failure[0] == s)
    if failure:
        log.error("probe_failed", extra={"step": failure[0], "reason": failure[1]})
    else:
        LAST_OK.set_to_current_time()
        log.info("probe_ok")
    return failure is None


if __name__ == "__main__":
    logs.setup()
    if "--once" in sys.argv:
        sys.exit(0 if run() else 1)
    start_http_server(config.METRICS_PORT)
    while True:
        run()
        time.sleep(INTERVAL)
