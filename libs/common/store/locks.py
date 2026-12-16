"""A lease per conversation. It expires on its own if its holder dies.

A row rather than an advisory lock: the holder waits on the model for seconds,
and must not keep a pooled connection busy meanwhile.
"""
from .pool import execute, fetch_one


def acquire(conversation_id: str, owner: str, ttl_seconds: float) -> bool:
    """Take the lease if it is free or expired. Of any number of callers, one succeeds."""
    return fetch_one("""
        INSERT INTO conversation_locks (conversation_id, owner, expires_at)
        VALUES (%s, %s, now() + make_interval(secs => %s))
        ON CONFLICT (conversation_id) DO UPDATE SET owner = excluded.owner, expires_at = excluded.expires_at
        WHERE conversation_locks.expires_at <= now()
        RETURNING owner
    """, (conversation_id, owner, ttl_seconds)) is not None


def release(conversation_id: str, owner: str) -> None:
    """Give the lease back, unless someone else has taken it over."""
    execute("DELETE FROM conversation_locks WHERE conversation_id = %s AND owner = %s",
            (conversation_id, owner), retry=True)
