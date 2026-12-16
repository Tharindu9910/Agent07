-- Schema for the support widget. Applied by scripts/migrate.py as neoji_owner.
-- Rules are constraints, so they hold whatever code (or person) writes the row.
-- Tables with expires_at are cleared by scripts/db_maintenance.py; readers also
-- filter on expires_at, so a late cleanup never extends a session or a code.

-- ---- customers ----

CREATE TABLE customers (
    nic          text COLLATE "C" PRIMARY KEY CHECK (nic ~ '^[A-Za-z0-9]{5,20}$'),
    phone_number text NOT NULL,
    card_number  text,
    status       text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'blocked', 'lost')),
    name         text,
    email        text,
    address      text,
    created_at   timestamptz NOT NULL DEFAULT now(),
    created_by   text,
    last_update  timestamptz,
    updated_by   text
);
CREATE UNIQUE INDEX customers_card_number_key ON customers (card_number) WHERE card_number IS NOT NULL;

-- Every change and deletion, whoever made it. The app role cannot touch this table:
-- only the trigger writes it.
CREATE TABLE customer_history (
    id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    nic        text NOT NULL,
    operation  text NOT NULL,
    old_row    jsonb NOT NULL,
    new_row    jsonb,
    actor      text,
    db_user    text NOT NULL,
    changed_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX customer_history_nic ON customer_history (nic, changed_at);

CREATE FUNCTION record_customer_change() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
    INSERT INTO customer_history (nic, operation, old_row, new_row, actor, db_user)
    VALUES (
        OLD.nic,
        TG_OP,
        to_jsonb(OLD),
        CASE WHEN TG_OP = 'UPDATE' THEN to_jsonb(NEW) END,
        -- A delete has no new row, so the data layer names the actor for the transaction.
        CASE WHEN TG_OP = 'UPDATE' THEN NEW.updated_by
             ELSE nullif(current_setting('neoji.actor', true), '') END,
        session_user
    );
    RETURN NULL;
END $$;

CREATE TRIGGER customers_history AFTER UPDATE OR DELETE ON customers
    FOR EACH ROW EXECUTE FUNCTION record_customer_change();

-- ---- staff ----

CREATE TABLE staff (
    email           text PRIMARY KEY CHECK (email = lower(email)),
    role            text NOT NULL CHECK (role IN ('agent', 'admin')),
    password_hash   text NOT NULL,
    disabled        boolean NOT NULL DEFAULT false,
    failed_attempts integer NOT NULL DEFAULT 0,
    locked_until    timestamptz,
    last_login_at   timestamptz,
    updated_at      timestamptz NOT NULL DEFAULT now()
);

-- ---- short-lived, write-heavy state ----
-- fillfactor leaves room on each page so counters update in place (HOT updates).

CREATE TABLE otps (
    id         text PRIMARY KEY,       -- keyed hash of the phone number
    hash       text NOT NULL,          -- keyed hash of the code
    attempts   integer NOT NULL DEFAULT 0,
    expires_at timestamptz NOT NULL
) WITH (fillfactor = 70);
CREATE INDEX otps_expires_at ON otps (expires_at);

CREATE TABLE rate_limits (
    id         text PRIMARY KEY,       -- hash of scope, key and window
    count      integer NOT NULL,
    expires_at timestamptz NOT NULL
) WITH (fillfactor = 70);
CREATE INDEX rate_limits_expires_at ON rate_limits (expires_at);

CREATE TABLE verified_sessions (
    session_id   text PRIMARY KEY,
    phone_number text NOT NULL,
    verified_at  timestamptz NOT NULL,
    expires_at   timestamptz NOT NULL
);
CREATE INDEX verified_sessions_expires_at ON verified_sessions (expires_at);

-- ---- conversations ----

CREATE TABLE conversations (
    id         text PRIMARY KEY,
    epoch      uuid NOT NULL,
    started_at timestamptz NOT NULL,
    turns      integer NOT NULL,
    usage      jsonb NOT NULL,
    expires_at timestamptz NOT NULL
);
CREATE INDEX conversations_expires_at ON conversations (expires_at);

CREATE TABLE conversation_messages (
    epoch           uuid NOT NULL,
    seq             integer NOT NULL,
    conversation_id text NOT NULL,
    fingerprint     text NOT NULL,
    -- json, not jsonb: provider blocks are replayed to the model, and jsonb reorders
    -- keys, which would change the request bytes and miss the prompt cache.
    message         json NOT NULL,
    expires_at      timestamptz NOT NULL,
    PRIMARY KEY (epoch, seq)
);
CREATE INDEX conversation_messages_expires_at ON conversation_messages (expires_at);

CREATE TABLE conversation_locks (
    conversation_id text PRIMARY KEY,
    owner           text NOT NULL,
    expires_at      timestamptz NOT NULL
) WITH (fillfactor = 70);
CREATE INDEX conversation_locks_expires_at ON conversation_locks (expires_at);

-- ---- audit log: append-only, one partition per month ----

CREATE TABLE audit_log (
    id         bigint GENERATED ALWAYS AS IDENTITY,
    at         timestamptz NOT NULL DEFAULT now(),
    session_id text NOT NULL,
    tool       text NOT NULL,
    args       json NOT NULL,
    success    boolean,
    error      text,
    PRIMARY KEY (id, at)
) PARTITION BY RANGE (at);
CREATE INDEX audit_log_at ON audit_log USING brin (at);
CREATE INDEX audit_log_session ON audit_log (session_id, at);

-- Catches rows if maintenance has not run, so an audit write never fails for that.
CREATE TABLE audit_log_default PARTITION OF audit_log DEFAULT;

CREATE FUNCTION ensure_audit_partitions(months_ahead integer) RETURNS void
    LANGUAGE plpgsql SET search_path = public, pg_temp AS $$
DECLARE
    first_month timestamp := date_trunc('month', now() AT TIME ZONE 'UTC');
    lower_bound timestamptz;
    upper_bound timestamptz;
    partition_name text;
BEGIN
    FOR i IN 0..months_ahead LOOP
        lower_bound := (first_month + make_interval(months => i)) AT TIME ZONE 'UTC';
        upper_bound := (first_month + make_interval(months => i + 1)) AT TIME ZONE 'UTC';
        partition_name := 'audit_log_' || to_char(first_month + make_interval(months => i), 'YYYY_MM');
        CONTINUE WHEN to_regclass('public.' || partition_name) IS NOT NULL;

        EXECUTE format('CREATE TABLE %I (LIKE audit_log INCLUDING DEFAULTS INCLUDING CONSTRAINTS)',
                       partition_name);
        -- Move anything that landed in the default partition for this month first.
        EXECUTE format('WITH moved AS (DELETE FROM audit_log_default WHERE at >= %L AND at < %L RETURNING *) '
                       'INSERT INTO %I SELECT * FROM moved', lower_bound, upper_bound, partition_name);
        EXECUTE format('ALTER TABLE audit_log ATTACH PARTITION %I FOR VALUES FROM (%L) TO (%L)',
                       partition_name, lower_bound, upper_bound);
    END LOOP;
END $$;

SELECT ensure_audit_partitions(3);

-- ---- what the services may do ----

REVOKE EXECUTE ON FUNCTION ensure_audit_partitions(integer), record_customer_change() FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO neoji_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON
    customers, staff, otps, rate_limits, verified_sessions,
    conversations, conversation_messages, conversation_locks
    TO neoji_app;
GRANT INSERT ON audit_log TO neoji_app;
