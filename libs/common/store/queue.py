"""The WhatsApp job queue.

Any number of workers may take jobs: SKIP LOCKED gives each job to one of them,
and a sender's jobs are taken strictly one at a time, oldest first, so replies
keep the order of the messages. A taken job is leased, and the lease lapses if
its worker dies. `attempts` also fences: a worker whose lease was taken over can
no longer record an outcome.
"""
from .pool import execute, fetch_all, fetch_one

CHANNEL = "whatsapp_jobs"
MAX_ATTEMPTS = 5
BACKOFF_SECONDS = (5, 30, 120, 600)
KEEP_SECONDS = 24 * 60 * 60  # outlives Meta's redeliveries


def enqueue(job_id: str, sender: str, body: str) -> bool:
    """Add a job and wake the workers. False if this message was already queued."""
    return fetch_one("""
        WITH added AS (
            INSERT INTO whatsapp_jobs (id, sender, body, expires_at)
            VALUES (%s, %s, %s, now() + make_interval(secs => %s))
            ON CONFLICT (id) DO NOTHING
            RETURNING id
        )
        SELECT pg_notify(%s, '') FROM added
    """, (job_id, sender, body, KEEP_SECONDS, CHANNEL), retry=True) is not None


def claim(limit: int, lease_seconds: float) -> list[dict]:
    """Lease up to `limit` due jobs, at most one per sender."""
    jobs = fetch_all("""
        WITH due AS MATERIALIZED (
            SELECT job.id FROM whatsapp_jobs AS job
            WHERE job.status = 'pending' AND job.run_at <= now()
              AND (job.locked_until IS NULL OR job.locked_until <= now())
              AND NOT EXISTS (
                  SELECT 1 FROM whatsapp_jobs AS older
                  WHERE older.sender = job.sender AND older.status = 'pending' AND older.seq < job.seq)
            ORDER BY job.seq
            LIMIT %s
            FOR UPDATE SKIP LOCKED
        )
        UPDATE whatsapp_jobs AS job
        SET attempts = job.attempts + 1, locked_until = now() + make_interval(secs => %s)
        FROM due WHERE job.id = due.id
        RETURNING job.id, job.seq, job.sender, job.body, job.attempts,
                  extract(epoch FROM now() - job.received_at)::float8 AS age_seconds
    """, (limit, lease_seconds))
    return sorted(jobs, key=lambda job: job["seq"])


def complete(job: dict) -> None:
    execute("""UPDATE whatsapp_jobs SET status = 'done', locked_until = NULL, last_error = NULL
               WHERE id = %s AND attempts = %s AND status = 'pending'""",
            (job["id"], job["attempts"]), retry=True)


def retry(job: dict, error: str) -> str | None:
    """Try again later, or give up after MAX_ATTEMPTS. Returns the new status."""
    delay = BACKOFF_SECONDS[min(job["attempts"], len(BACKOFF_SECONDS)) - 1]
    row = fetch_one("""
        UPDATE whatsapp_jobs
        SET status = CASE WHEN attempts >= %s THEN 'failed' ELSE 'pending' END,
            run_at = now() + make_interval(secs => %s), locked_until = NULL, last_error = %s
        WHERE id = %s AND attempts = %s AND status = 'pending'
        RETURNING status
    """, (MAX_ATTEMPTS, delay, error, job["id"], job["attempts"]))
    return row["status"] if row else None


def fail(job: dict, error: str) -> None:
    """Give up now. The row stays until it expires, for someone to look at."""
    execute("""UPDATE whatsapp_jobs SET status = 'failed', locked_until = NULL, last_error = %s
               WHERE id = %s AND attempts = %s AND status = 'pending'""",
            (error, job["id"], job["attempts"]), retry=True)
