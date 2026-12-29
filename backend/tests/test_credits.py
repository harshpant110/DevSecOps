"""Job reliability and credit integrity. Balance is (balance, reserved); a video costs 10, sign-up gives 100."""
from concurrent.futures import ThreadPoolExecutor

import psycopg
import pytest

from app.worker import generate


def kinds(owner, job_id):
    return [r["kind"] for r in owner.execute("SELECT kind FROM credit_ledger WHERE job_id = %s ORDER BY id", (job_id,))]


def make_due(owner, job_id):
    owner.execute("UPDATE jobs SET next_attempt_at = now() WHERE id = %s", (job_id,))


def expire_lease(owner, job_id):
    owner.execute("UPDATE jobs SET lease_expires_at = now() - interval '1 second' WHERE id = %s", (job_id,))


@pytest.fixture(autouse=True)
def ledger_always_balances(owner):
    yield
    assert owner.execute("SELECT * FROM credit_mismatches").fetchall() == []


def test_success_reserves_then_charges_once(user, owner, worker_db):
    r = user.generate()
    assert r.status_code == 202
    job = r.json()["job_id"]
    assert user.credits() == (100, 10)
    generate(job)
    assert user.job(job)["status"] == "succeeded"
    assert user.credits() == (90, 0)
    generate(job)  # duplicate delivery of the same message
    assert user.credits() == (90, 0)
    assert kinds(owner, job) == ["reserve", "charge"]
    assert user.get(f"/api/jobs/{job}/result").headers["content-type"].startswith("image/svg")


def test_permanent_failure_releases(user, owner, worker_db):
    job = user.generate(simulate="fail").json()["job_id"]
    generate(job)
    assert user.job(job)["status"] == "failed"
    assert user.credits() == (100, 0)
    assert kinds(owner, job) == ["reserve", "release"]


def test_transient_failure_retries_with_backoff_and_charges_once(user, owner, worker_db):
    job = user.generate(simulate="flaky").json()["job_id"]
    generate(job)
    assert user.job(job)["status"] == "queued"
    generate(job)  # too early: backoff has not passed
    assert user.job(job)["attempts"] == 1
    make_due(owner, job)
    generate(job)
    assert user.job(job)["status"] == "succeeded"
    assert user.credits() == (90, 0)
    assert kinds(owner, job) == ["reserve", "charge"]


def test_idempotency_key(user):
    first, second = user.generate("same-key-1"), user.generate("same-key-1")
    assert (first.status_code, second.status_code) == (202, 200)
    assert first.json()["job_id"] == second.json()["job_id"]
    assert user.generate("same-key-1", brief="different").status_code == 409
    assert user.credits() == (100, 10)


def test_concurrent_duplicates_create_one_job(user):
    with ThreadPoolExecutor(8) as ex:
        ids = {r.json()["job_id"] for r in ex.map(lambda _: user.generate("double-click"), range(8))}
    assert len(ids) == 1
    assert user.credits() == (100, 10)


def test_limits(user, owner, worker_db):
    ids = [user.generate().json()["job_id"] for _ in range(5)]
    assert user.generate().json()["error"] == "too_many_active_jobs"
    for i in ids:
        generate(i)
    for _ in range(5):
        generate(user.generate().json()["job_id"])
    assert user.credits() == (0, 0)
    assert user.generate().status_code == 402


def test_worker_crash_before_completion_is_recovered(user, owner, worker_db):
    job = user.generate().json()["job_id"]
    dead = worker_db.execute("SELECT * FROM claim_job(%s, 60)", (job,)).fetchone()  # then the process dies
    assert worker_db.execute("SELECT * FROM reap_jobs(9999)").fetchall() == []  # lease still valid
    expire_lease(owner, job)
    assert worker_db.execute("SELECT outcome FROM reap_jobs(9999)").fetchone()["outcome"] == "requeued"
    assert user.credits() == (100, 10)  # still reserved, not charged
    make_due(owner, job)
    generate(job)
    assert user.credits() == (90, 0)
    # The first worker was only frozen and now reports: its fencing token is stale.
    assert not worker_db.execute("SELECT complete_job(%s, %s) AS ok", (job, dead["lock_token"])).fetchone()["ok"]
    assert worker_db.execute("SELECT fail_job(%s, %s, 'x', true) AS o", (job, dead["lock_token"])).fetchone()["o"] == "lost"
    assert user.credits() == (90, 0)
    assert kinds(owner, job) == ["reserve", "charge"]


def test_repeated_crashes_end_in_a_refund(user, owner, worker_db):
    job = user.generate().json()["job_id"]
    for _ in range(3):
        make_due(owner, job)
        assert worker_db.execute("SELECT 1 FROM claim_job(%s, 60)", (job,)).fetchone()
        expire_lease(owner, job)
        worker_db.execute("SELECT * FROM reap_jobs(9999)")
    assert user.job(job)["status"] == "failed"
    assert user.credits() == (100, 0)


def test_job_nobody_picks_up_is_refunded(user, owner, worker_db):
    job = user.generate().json()["job_id"]
    owner.execute("UPDATE jobs SET created_at = now() - interval '7 hours' WHERE id = %s", (job,))
    rows = worker_db.execute("SELECT * FROM reap_jobs(6 * 3600)").fetchall()
    assert [(str(r["job_id"]), r["reason"]) for r in rows] == [(job, "expired_in_queue")]
    assert user.credits() == (100, 0)


def test_outbox_redispatches_lost_messages(user, owner, worker_db):
    job = user.generate().json()["job_id"]

    def due(empty):
        return job in [str(r["job_id"]) for r in worker_db.execute("SELECT * FROM take_due_jobs(%s, 100)", (empty,))]
    assert due(True)
    assert not due(True)  # just published
    owner.execute("UPDATE jobs SET dispatched_at = now() - interval '2 minutes' WHERE id = %s", (job,))
    assert not due(False)  # a long queue explains the wait
    assert due(True)  # an empty queue means the message is gone


def test_database_refuses_double_settlement(user, owner, worker_db):
    job = user.generate().json()["job_id"]
    generate(job)
    for kind in ("charge", "release"):
        with pytest.raises(psycopg.errors.UniqueViolation):
            owner.execute("""INSERT INTO credit_ledger (user_id, job_id, kind, balance_delta, reserved_delta)
                             SELECT user_id, id, %s, -10, -10 FROM jobs WHERE id = %s""", (kind, job))
    with pytest.raises(psycopg.errors.RaiseException, match="append-only"):
        owner.execute("DELETE FROM credit_ledger")
