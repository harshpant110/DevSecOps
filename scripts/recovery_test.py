#!/usr/bin/env python3
"""Break the running local stack on purpose and check that no job is lost and no credit is charged twice.

Kills the worker during a job, loses the queue, repeats messages, stops Redis, and sends a malformed message. Only this
project's containers are touched and no volume is removed. Takes about seven minutes with the default 30-90 second jobs.
"""
import json
import os
import subprocess
import sys
import time
import urllib.request
import uuid
from pathlib import Path

os.chdir(Path(__file__).parent.parent)
ENV = dict(line.split("=", 1) for line in Path(".env").read_text().splitlines() if "=" in line and line[0] != "#")
BASE = f"http://localhost:{ENV['EDGE_PORT']}/api"
opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor())
failures = 0


def sh(*args: str) -> str:
    return subprocess.run(args, check=True, capture_output=True, text=True).stdout.strip()


def dc(*args: str) -> str:
    return sh("docker", "compose", *args)


def sql(query: str) -> str:
    return dc("exec", "-T", "postgres", "psql", "-U", "postgres", "edxso", "-Atc", query)


def api(method: str, path: str, body=None, **headers):
    req = urllib.request.Request(BASE + path, json.dumps(body).encode() if body else None,
                                 {"Content-Type": "application/json", "User-Agent": "edxso-recovery-test", **headers}, method=method)
    with opener.open(req, timeout=10) as r:
        return json.loads(r.read())


def submit(name: str) -> str:
    return api("POST", "/generate", {"product_name": name}, **{"Idempotency-Key": uuid.uuid4().hex})["job_id"]


def wait(job: str, *status: str, timeout: int = 300) -> dict:
    end = time.time() + timeout
    while time.time() < end:
        try:
            j = api("GET", f"/jobs/{job}")
        except OSError:
            j = {"status": "?"}
        if j["status"] in status:
            return j
        time.sleep(2)
    sys.exit(f"timeout: job {job} never became {status}")


def check(name: str, ok: bool, detail: str = "") -> None:
    global failures
    failures += not ok
    print(f"{time.strftime('%T')}  {'PASS' if ok else 'FAIL'}  {name}  {detail}", flush=True)


def ledger(job: str) -> str:
    return sql(f"SELECT string_agg(kind, ',' ORDER BY id) FROM app.credit_ledger WHERE job_id = '{job}'")


api("POST", "/auth/login", {"email": "load50@example.test", "password": ENV["LOADTEST_PASSWORD"]})

# 1. SIGKILL the worker in the middle of a job.
job = submit("Recovery: killed worker")
wait(job, "running")
time.sleep(5)
for c in dc("ps", "-q", "worker").split():
    sh("docker", "kill", "--signal", "KILL", c)
print(f"{time.strftime('%T')}  worker killed while running {job}")
dc("up", "-d", "--no-deps", "--no-build", "worker")
time.sleep(5)
check("job is still marked running until its lease expires", api("GET", f"/jobs/{job}")["status"] == "running", ledger(job))
j = wait(job, "queued")
check("reaper returned the job to the queue", j["error_code"] == "worker_lost", f"attempt {j['attempts']}, ledger {ledger(job)}")
j = wait(job, "succeeded", "failed")
check("second attempt finished it", j["status"] == "succeeded" and j["attempts"] == 2, f"attempt {j['attempts']}")
check("charged exactly once", ledger(job) == "reserve,charge", ledger(job))

# 2. Deliver the finished job's message again, five times.
sh("docker", "compose", "exec", "-T", "dispatcher", "python", "-c",
   f"from app.worker import generate\nfor _ in range(5): generate.delay('{job}')")
time.sleep(5)
check("five repeated messages changed nothing", ledger(job) == "reserve,charge", ledger(job))

# 3. Submit while Redis is down, 4. then lose a message that was already published.
dc("stop", "redis")
job = submit("Recovery: Redis down")
check("job accepted while Redis is down", True, job)
time.sleep(3)
check("and waits in PostgreSQL", api("GET", f"/jobs/{job}")["status"] == "queued")
dc("start", "redis")
j = wait(job, "succeeded", "failed")
check("job ran after Redis came back", j["status"] == "succeeded", ledger(job))

dc("stop", "worker")
job = submit("Recovery: lost message")
time.sleep(4)
sent = sql(f"SELECT dispatched_at IS NOT NULL FROM app.jobs WHERE id = '{job}'")
removed = dc("exec", "-T", "redis", "redis-cli", "del", "generate")
print(f"{time.strftime('%T')}  published={sent}, queue deleted={removed}")
dc("start", "worker")
j = wait(job, "succeeded", "failed")
check("lost message was published again", j["status"] == "succeeded", ledger(job))

# 5. A message Celery cannot read. It stops the worker, so Docker has to bring it back.
def restarts() -> int:
    return int(sh("docker", "inspect", "-f", "{{.RestartCount}}", dc("ps", "-aq", "worker")))


before = restarts()
dc("exec", "-T", "redis", "redis-cli", "lpush", "generate", "not json")
job = submit("Recovery: malformed message")
j = wait(job, "succeeded", "failed")
check("worker restarted itself after a malformed message", j["status"] == "succeeded" and restarts() == before + 1, ledger(job))

check("restarted worker logs in with the current password",
      "authentication failed" not in dc("logs", "--since", "5m", "worker"))
check("every account matches its ledger", sql("SELECT count(*) FROM app.credit_mismatches") == "0")
check("no job was charged or released twice", sql("""SELECT count(*) FROM (SELECT job_id FROM app.credit_ledger
    WHERE kind IN ('charge', 'release') GROUP BY job_id HAVING count(*) > 1) t""") == "0")
sys.exit(failures)
