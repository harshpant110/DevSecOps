-- Runs as role app_owner (NOLOGIN, not a superuser) inside schema "app".
--
-- Trust model: login roles never write tables directly. Every state change goes
-- through a SECURITY DEFINER function below, so a job transition and its credit
-- ledger entry always commit together, whatever the calling code does.

-- ---------------------------------------------------------------- tables
CREATE TABLE users (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    email         text NOT NULL UNIQUE CHECK (email = lower(email) AND length(email) <= 254),
    password_hash text NOT NULL,
    role          text NOT NULL DEFAULT 'user' CHECK (role IN ('user', 'admin')),
    created_at    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE sessions (
    token_hash bytea PRIMARY KEY,              -- sha256 of the cookie, never the cookie itself
    user_id    uuid NOT NULL REFERENCES users ON DELETE CASCADE,
    expires_at timestamptz NOT NULL
);
CREATE INDEX sessions_user ON sessions (user_id);

CREATE TABLE credit_accounts (
    user_id  uuid PRIMARY KEY REFERENCES users,
    balance  integer NOT NULL CHECK (balance >= 0),
    reserved integer NOT NULL DEFAULT 0 CHECK (reserved >= 0),
    CHECK (reserved <= balance)                -- available = balance - reserved, never negative
);

CREATE TABLE jobs (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id          uuid NOT NULL REFERENCES users,
    idempotency_key  text NOT NULL CHECK (length(idempotency_key) BETWEEN 8 AND 100),
    request_hash     text NOT NULL,
    product_name     text NOT NULL CHECK (length(product_name) BETWEEN 1 AND 80),
    brief            text NOT NULL CHECK (length(brief) <= 500),
    style            text NOT NULL,
    simulate         text NOT NULL DEFAULT 'success' CHECK (simulate IN ('success', 'flaky', 'fail')),
    status           text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'running', 'succeeded', 'failed')),
    cost             integer NOT NULL CHECK (cost > 0),
    attempts         integer NOT NULL DEFAULT 0,
    max_attempts     integer NOT NULL DEFAULT 3,
    next_attempt_at  timestamptz NOT NULL DEFAULT now(),
    dispatched_at    timestamptz,              -- last time a queue message was published
    lock_token       uuid,                     -- fencing token of the current attempt
    lease_expires_at timestamptz,
    error_code       text,
    request_id       text,
    created_at       timestamptz NOT NULL DEFAULT now(),
    started_at       timestamptz,
    finished_at      timestamptz,
    UNIQUE (user_id, idempotency_key)
);
CREATE INDEX jobs_user_recent ON jobs (user_id, created_at DESC, id DESC);
CREATE INDEX jobs_open ON jobs (status, next_attempt_at) WHERE status IN ('queued', 'running');

CREATE TABLE credit_ledger (
    id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id        uuid NOT NULL REFERENCES users,
    job_id         uuid REFERENCES jobs,
    kind           text NOT NULL CHECK (kind IN ('grant', 'reserve', 'charge', 'release')),
    balance_delta  integer NOT NULL,
    reserved_delta integer NOT NULL,
    note           text NOT NULL DEFAULT '',
    created_at     timestamptz NOT NULL DEFAULT now(),
    CHECK ((kind = 'grant') = (job_id IS NULL))
);
CREATE INDEX ledger_user ON credit_ledger (user_id, id DESC);
-- The database itself refuses a second reservation, or a second settlement of any kind.
CREATE UNIQUE INDEX ledger_one_reserve ON credit_ledger (job_id) WHERE kind = 'reserve';
CREATE UNIQUE INDEX ledger_one_settlement ON credit_ledger (job_id) WHERE kind IN ('charge', 'release');

CREATE TABLE audit_log (
    id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    actor      text NOT NULL,
    action     text NOT NULL,
    target     text NOT NULL,
    detail     jsonb NOT NULL DEFAULT '{}',
    request_id text,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE FUNCTION forbid_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION '% is append-only', TG_TABLE_NAME;
END $$;
CREATE TRIGGER ledger_append_only BEFORE UPDATE OR DELETE OR TRUNCATE ON credit_ledger
    FOR EACH STATEMENT EXECUTE FUNCTION forbid_change();
CREATE TRIGGER audit_append_only BEFORE UPDATE OR DELETE OR TRUNCATE ON audit_log
    FOR EACH STATEMENT EXECUTE FUNCTION forbid_change();

-- ---------------------------------------------------------------- row level security
CREATE FUNCTION current_user_id() RETURNS uuid LANGUAGE sql STABLE AS
$$ SELECT nullif(current_setting('app.user_id', true), '')::uuid $$;

ALTER TABLE users           ENABLE ROW LEVEL SECURITY;
ALTER TABLE sessions        ENABLE ROW LEVEL SECURITY;  -- no policy: nobody but the owner
ALTER TABLE credit_accounts ENABLE ROW LEVEL SECURITY;
ALTER TABLE jobs            ENABLE ROW LEVEL SECURITY;
ALTER TABLE credit_ledger   ENABLE ROW LEVEL SECURITY;
ALTER TABLE audit_log       ENABLE ROW LEVEL SECURITY;  -- no policy: nobody but the owner

CREATE POLICY own_row ON users           FOR SELECT TO edxso_api USING (id = (SELECT current_user_id()));
CREATE POLICY own_row ON credit_accounts FOR SELECT TO edxso_api USING (user_id = (SELECT current_user_id()));
CREATE POLICY own_row ON jobs            FOR SELECT TO edxso_api USING (user_id = (SELECT current_user_id()));
CREATE POLICY own_row ON credit_ledger   FOR SELECT TO edxso_api USING (user_id = (SELECT current_user_id()));

-- ---------------------------------------------------------------- identity (API)
CREATE FUNCTION register_user(p_email text, p_password_hash text) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path = app, pg_temp AS $$
DECLARE v_id uuid;
BEGIN
    INSERT INTO users (email, password_hash) VALUES (lower(p_email), p_password_hash) RETURNING id INTO v_id;
    INSERT INTO credit_accounts (user_id, balance) VALUES (v_id, 100);
    INSERT INTO credit_ledger (user_id, kind, balance_delta, reserved_delta, note)
        VALUES (v_id, 'grant', 100, 0, 'signup credits');
    RETURN v_id;
END $$;

CREATE FUNCTION login_lookup(p_email text) RETURNS TABLE (id uuid, password_hash text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = app, pg_temp AS
$$ SELECT u.id, u.password_hash FROM users u WHERE u.email = lower(p_email) $$;

CREATE FUNCTION create_session(p_user uuid, p_token_hash bytea, p_ttl_seconds integer) RETURNS void
LANGUAGE sql SECURITY DEFINER SET search_path = app, pg_temp AS $$
    DELETE FROM sessions WHERE user_id = p_user AND expires_at < now();
    INSERT INTO sessions VALUES (p_token_hash, p_user, now() + make_interval(secs => p_ttl_seconds));
$$;

CREATE FUNCTION session_user_info(p_token_hash bytea) RETURNS TABLE (id uuid, email text, role text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = app, pg_temp AS $$
    SELECT u.id, u.email, u.role FROM sessions s JOIN users u ON u.id = s.user_id
    WHERE s.token_hash = p_token_hash AND s.expires_at > now()
$$;

CREATE FUNCTION delete_session(p_token_hash bytea) RETURNS void
LANGUAGE sql SECURITY DEFINER SET search_path = app, pg_temp AS
$$ DELETE FROM sessions WHERE token_hash = p_token_hash $$;

-- ---------------------------------------------------------------- job submission (API)
-- The user comes from the transaction's app.user_id, not from an argument.
CREATE FUNCTION submit_job(p_key text, p_request_hash text, p_product text, p_brief text, p_style text,
                           p_simulate text, p_cost integer, p_max_active integer, p_request_id text)
RETURNS TABLE (job_id uuid, created boolean)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = app, pg_temp AS $$
DECLARE
    v_user uuid := current_user_id();
    v_acct credit_accounts;
    v_old  jobs;
    v_id   uuid;
BEGIN
    -- Row lock serialises submissions per user: two identical requests cannot both insert.
    SELECT * INTO v_acct FROM credit_accounts WHERE user_id = v_user FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'unknown_user'; END IF;

    SELECT * INTO v_old FROM jobs WHERE user_id = v_user AND idempotency_key = p_key;
    IF FOUND THEN
        IF v_old.request_hash <> p_request_hash THEN RAISE EXCEPTION 'idempotency_conflict'; END IF;
        RETURN QUERY SELECT v_old.id, false;
        RETURN;
    END IF;

    IF (SELECT count(*) FROM jobs WHERE user_id = v_user AND status IN ('queued', 'running')) >= p_max_active THEN
        RAISE EXCEPTION 'too_many_active_jobs';
    END IF;
    IF v_acct.balance - v_acct.reserved < p_cost THEN RAISE EXCEPTION 'insufficient_credits'; END IF;

    INSERT INTO jobs (user_id, idempotency_key, request_hash, product_name, brief, style, simulate, cost, request_id)
        VALUES (v_user, p_key, p_request_hash, p_product, p_brief, p_style, p_simulate, p_cost, p_request_id)
        RETURNING id INTO v_id;
    UPDATE credit_accounts SET reserved = reserved + p_cost WHERE user_id = v_user;
    INSERT INTO credit_ledger (user_id, job_id, kind, balance_delta, reserved_delta)
        VALUES (v_user, v_id, 'reserve', 0, p_cost);
    RETURN QUERY SELECT v_id, true;
END $$;

-- ---------------------------------------------------------------- job execution (worker, dispatcher)
CREATE FUNCTION claim_job(p_job uuid, p_lease_seconds integer)
RETURNS TABLE (lock_token uuid, attempt integer, product_name text, brief text, style text, simulate text, request_id text)
LANGUAGE sql SECURITY DEFINER SET search_path = app, pg_temp AS $$
    UPDATE jobs j SET status = 'running', attempts = j.attempts + 1, lock_token = gen_random_uuid(),
                      lease_expires_at = now() + make_interval(secs => p_lease_seconds),
                      started_at = coalesce(j.started_at, now())
    WHERE j.id = p_job AND j.status = 'queued' AND j.next_attempt_at <= now()
    RETURNING j.lock_token, j.attempts, j.product_name, j.brief, j.style, j.simulate, j.request_id
$$;

CREATE FUNCTION heartbeat_job(p_job uuid, p_token uuid, p_lease_seconds integer) RETURNS boolean
LANGUAGE sql SECURITY DEFINER SET search_path = app, pg_temp AS $$
    WITH u AS (UPDATE jobs SET lease_expires_at = now() + make_interval(secs => p_lease_seconds)
               WHERE id = p_job AND lock_token = p_token AND status = 'running' RETURNING 1)
    SELECT EXISTS (SELECT 1 FROM u)
$$;

-- Success: mark the job and charge, in one transaction. False means this attempt no longer owns the job.
CREATE FUNCTION complete_job(p_job uuid, p_token uuid) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = app, pg_temp AS $$
DECLARE v jobs;
BEGIN
    UPDATE jobs SET status = 'succeeded', finished_at = now(), lock_token = NULL, lease_expires_at = NULL, error_code = NULL
        WHERE id = p_job AND lock_token = p_token AND status = 'running' RETURNING * INTO v;
    IF NOT FOUND THEN RETURN false; END IF;
    UPDATE credit_accounts SET balance = balance - v.cost, reserved = reserved - v.cost WHERE user_id = v.user_id;
    INSERT INTO credit_ledger (user_id, job_id, kind, balance_delta, reserved_delta)
        VALUES (v.user_id, v.id, 'charge', -v.cost, -v.cost);
    RETURN true;
END $$;

-- Shared by worker-reported failures and the reaper. Caller must hold the job's row lock.
CREATE FUNCTION settle_failure(p_job uuid, p_error text, p_retryable boolean) RETURNS text
LANGUAGE plpgsql SET search_path = app, pg_temp AS $$
DECLARE v jobs;
BEGIN
    SELECT * INTO STRICT v FROM jobs WHERE id = p_job;
    IF p_retryable AND v.attempts < v.max_attempts THEN
        UPDATE jobs SET status = 'queued', lock_token = NULL, lease_expires_at = NULL, dispatched_at = NULL,
                        error_code = p_error, next_attempt_at = now() + make_interval(secs => 5 * 2 ^ (v.attempts - 1))
            WHERE id = p_job;
        RETURN 'requeued';
    END IF;
    UPDATE jobs SET status = 'failed', finished_at = now(), lock_token = NULL, lease_expires_at = NULL, error_code = p_error
        WHERE id = p_job;
    UPDATE credit_accounts SET reserved = reserved - v.cost WHERE user_id = v.user_id;
    INSERT INTO credit_ledger (user_id, job_id, kind, balance_delta, reserved_delta, note)
        VALUES (v.user_id, v.id, 'release', 0, -v.cost, p_error);
    RETURN 'failed';
END $$;

CREATE FUNCTION fail_job(p_job uuid, p_token uuid, p_error text, p_retryable boolean) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path = app, pg_temp AS $$
BEGIN
    PERFORM 1 FROM jobs WHERE id = p_job AND lock_token = p_token AND status = 'running' FOR UPDATE;
    IF NOT FOUND THEN RETURN 'lost'; END IF;
    RETURN settle_failure(p_job, p_error, p_retryable);
END $$;

-- Recover abandoned work: expired leases (worker died) and jobs nobody picked up for too long.
CREATE FUNCTION reap_jobs(p_max_queued_seconds integer) RETURNS TABLE (job_id uuid, reason text, outcome text)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = app, pg_temp AS $$
DECLARE r record;
BEGIN
    FOR r IN SELECT id, status FROM jobs
             WHERE (status = 'running' AND lease_expires_at < now())
                OR (status = 'queued' AND created_at < now() - make_interval(secs => p_max_queued_seconds))
             ORDER BY created_at LIMIT 200 FOR UPDATE SKIP LOCKED
    LOOP
        job_id := r.id;
        reason := CASE r.status WHEN 'running' THEN 'worker_lost' ELSE 'expired_in_queue' END;
        outcome := settle_failure(r.id, reason, r.status = 'running');
        RETURN NEXT;
    END LOOP;
END $$;

-- Transactional outbox. The caller publishes the returned ids BEFORE committing, so a failed
-- publish rolls back; a crash in between only causes a duplicate message, which claim_job ignores.
CREATE FUNCTION take_due_jobs(p_queue_empty boolean, p_limit integer) RETURNS TABLE (job_id uuid, request_id text)
LANGUAGE sql SECURITY DEFINER SET search_path = app, pg_temp AS $$
    UPDATE jobs j SET dispatched_at = now() WHERE j.id IN (
        SELECT id FROM jobs
        WHERE status = 'queued' AND next_attempt_at <= now()
          AND (dispatched_at IS NULL
               -- message lost (e.g. Redis wiped): publish again
               OR dispatched_at < now() - CASE WHEN p_queue_empty THEN interval '60 seconds' ELSE interval '15 minutes' END)
        ORDER BY created_at LIMIT p_limit FOR UPDATE SKIP LOCKED)
    RETURNING j.id, j.request_id
$$;

-- ---------------------------------------------------------------- operations
CREATE VIEW credit_mismatches AS
    SELECT a.user_id, a.balance, a.reserved, l.balance AS ledger_balance, l.reserved AS ledger_reserved
    FROM credit_accounts a
    LEFT JOIN (SELECT user_id, sum(balance_delta) AS balance, sum(reserved_delta) AS reserved
               FROM credit_ledger GROUP BY user_id) l USING (user_id)
    WHERE (a.balance, a.reserved) IS DISTINCT FROM (l.balance, l.reserved);

-- shortcut: full-table counts on every scrape, move to incremental counters past ~1M jobs
CREATE FUNCTION ops_stats() RETURNS json
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = app, pg_temp AS $$
    SELECT json_build_object(
        'queued',    count(*) FILTER (WHERE status = 'queued'),
        'running',   count(*) FILTER (WHERE status = 'running'),
        'succeeded', count(*) FILTER (WHERE status = 'succeeded'),
        'failed',    count(*) FILTER (WHERE status = 'failed'),
        'oldest_queued_seconds', coalesce(extract(epoch FROM now() - min(created_at) FILTER (WHERE status = 'queued')), 0),
        'credit_mismatches', (SELECT count(*) FROM credit_mismatches),
        'db_connections', (SELECT count(*) FROM pg_stat_activity WHERE datname = current_database()))
    FROM jobs
$$;

-- ---------------------------------------------------------------- admin (role is re-checked here)
CREATE FUNCTION require_admin() RETURNS text
LANGUAGE plpgsql STABLE SET search_path = app, pg_temp AS $$
DECLARE v_email text;
BEGIN
    SELECT email INTO v_email FROM users WHERE id = current_user_id() AND role = 'admin';
    IF NOT FOUND THEN RAISE EXCEPTION 'forbidden'; END IF;
    RETURN v_email;
END $$;

CREATE FUNCTION admin_stats() RETURNS json
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = app, pg_temp AS $$
BEGIN
    PERFORM require_admin();
    RETURN ops_stats();
END $$;

CREATE FUNCTION admin_grant(p_email text, p_amount integer, p_note text, p_request_id text) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path = app, pg_temp AS $$
DECLARE v_admin text := require_admin(); v_user uuid; v_balance integer;
BEGIN
    IF p_amount NOT BETWEEN 1 AND 10000 THEN RAISE EXCEPTION 'invalid_amount'; END IF;
    SELECT id INTO v_user FROM users WHERE email = lower(p_email);
    IF NOT FOUND THEN RAISE EXCEPTION 'unknown_user'; END IF;
    UPDATE credit_accounts SET balance = balance + p_amount WHERE user_id = v_user RETURNING balance INTO v_balance;
    INSERT INTO credit_ledger (user_id, kind, balance_delta, reserved_delta, note) VALUES (v_user, 'grant', p_amount, 0, p_note);
    INSERT INTO audit_log (actor, action, target, detail, request_id)
        VALUES (v_admin, 'credit_grant', lower(p_email), json_build_object('amount', p_amount, 'note', p_note), p_request_id);
    RETURN v_balance;
END $$;

-- ---------------------------------------------------------------- privileges
REVOKE ALL ON ALL TABLES IN SCHEMA app FROM PUBLIC;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA app FROM PUBLIC;

GRANT USAGE ON SCHEMA app TO edxso_api, edxso_worker;
GRANT SELECT (id, email, role, created_at) ON users TO edxso_api;   -- not password_hash
GRANT SELECT ON credit_accounts, jobs, credit_ledger TO edxso_api;
GRANT EXECUTE ON FUNCTION current_user_id(), register_user(text, text), login_lookup(text),
    create_session(uuid, bytea, integer), session_user_info(bytea), delete_session(bytea),
    submit_job(text, text, text, text, text, text, integer, integer, text),
    admin_stats(), admin_grant(text, integer, text, text) TO edxso_api;
-- The worker role can read no table at all.
GRANT EXECUTE ON FUNCTION claim_job(uuid, integer), heartbeat_job(uuid, uuid, integer), complete_job(uuid, uuid),
    fail_job(uuid, uuid, text, boolean), reap_jobs(integer), take_due_jobs(boolean, integer), ops_stats() TO edxso_worker;
