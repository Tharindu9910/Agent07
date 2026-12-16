"""Staff accounts and the sign-in lockout."""
from .pool import execute, fetch_one


def get(email: str) -> dict | None:
    return fetch_one("SELECT email, role, password_hash, disabled, failed_attempts, locked_until "
                     "FROM staff WHERE email = %s", (email,), retry=True)


def upsert(email: str, role: str, password_hash: str) -> None:
    """Create an account, or reset an existing one's role, password and lockout."""
    execute("""
        INSERT INTO staff (email, role, password_hash) VALUES (%s, %s, %s)
        ON CONFLICT (email) DO UPDATE SET
            role = excluded.role, password_hash = excluded.password_hash, disabled = false,
            failed_attempts = 0, locked_until = NULL, updated_at = now()
    """, (email, role, password_hash), retry=True)


def record_failure(email: str, max_failures: int, lock_seconds: int) -> None:
    """Count a failed sign-in and lock the account at `max_failures`, in one statement."""
    execute("""
        UPDATE staff SET
            failed_attempts = CASE WHEN failed_attempts + 1 >= %(max)s THEN 0 ELSE failed_attempts + 1 END,
            locked_until = CASE WHEN failed_attempts + 1 >= %(max)s
                                THEN now() + make_interval(secs => %(lock)s)
                                ELSE locked_until END
        WHERE email = %(email)s
    """, {"email": email, "max": max_failures, "lock": lock_seconds})


def record_success(email: str, password_hash: str | None = None) -> bool:
    """Reset the counter, unless the account was locked or disabled since it was read."""
    return execute("""
        UPDATE staff SET failed_attempts = 0, locked_until = NULL, last_login_at = now(),
                         password_hash = coalesce(%s, password_hash)
        WHERE email = %s AND NOT disabled AND (locked_until IS NULL OR locked_until <= now())
    """, (password_hash, email)) > 0
