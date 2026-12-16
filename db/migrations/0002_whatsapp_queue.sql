-- Incoming WhatsApp messages waiting for an answer (apps/whatsapp-worker).

CREATE TABLE whatsapp_jobs (
    id           text PRIMARY KEY,   -- hash of Meta's message ID: a redelivery is ignored
    seq          bigint GENERATED ALWAYS AS IDENTITY,  -- arrival order
    sender       text NOT NULL,
    body         text NOT NULL,
    received_at  timestamptz NOT NULL DEFAULT now(),
    run_at       timestamptz NOT NULL DEFAULT now(),
    attempts     integer NOT NULL DEFAULT 0,
    locked_until timestamptz,        -- a worker's lease; it lapses if the worker dies
    status       text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'done', 'failed')),
    last_error   text,               -- an error class name, never message content
    expires_at   timestamptz NOT NULL
) WITH (fillfactor = 70);
CREATE INDEX whatsapp_jobs_due ON whatsapp_jobs (seq) WHERE status = 'pending';
CREATE INDEX whatsapp_jobs_sender ON whatsapp_jobs (sender, seq) WHERE status = 'pending';
CREATE INDEX whatsapp_jobs_expires_at ON whatsapp_jobs (expires_at);

-- Workers never delete: finished rows are what stop a redelivery, until they expire.
GRANT SELECT, INSERT, UPDATE ON whatsapp_jobs TO neoji_app;
