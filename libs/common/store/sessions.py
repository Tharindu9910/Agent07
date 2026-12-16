"""Chat sessions that have proved, by passcode, that they control a phone number."""
from .pool import execute, fetch_one


def verify(session_id: str, phone_number: str, ttl_seconds: int) -> None:
    execute("""
        INSERT INTO verified_sessions (session_id, phone_number, verified_at, expires_at)
        VALUES (%s, %s, now(), now() + make_interval(secs => %s))
        ON CONFLICT (session_id) DO UPDATE SET
            phone_number = excluded.phone_number, verified_at = excluded.verified_at,
            expires_at = excluded.expires_at
    """, (session_id, phone_number, ttl_seconds), retry=True)


def verified_phone(session_id: str) -> str | None:
    """The phone number this session proved it controls, if that proof has not expired."""
    row = fetch_one("SELECT phone_number FROM verified_sessions WHERE session_id = %s AND expires_at > now()",
                    (session_id,), retry=True)
    return row and row["phone_number"]
