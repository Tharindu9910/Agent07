"""One-time passcodes. Only keyed hashes are stored; common/otp.py computes them."""
import hmac

from .pool import execute, tx


def issue(key: str, code_hash: str, ttl_seconds: int) -> None:
    """Store a fresh code, replacing any earlier one."""
    execute("""
        INSERT INTO otps (id, hash, attempts, expires_at)
        VALUES (%s, %s, 0, now() + make_interval(secs => %s))
        ON CONFLICT (id) DO UPDATE SET hash = excluded.hash, attempts = 0, expires_at = excluded.expires_at
    """, (key, code_hash, ttl_seconds), retry=True)


def redeem(key: str, code_hash: str, max_attempts: int) -> bool:
    """Count one guess and say whether it was right. A used or exhausted code is deleted.

    The first statement locks the row until commit, so parallel guesses are counted
    one at a time: no more than `max_attempts`, and a right code works only once.
    """
    with tx() as conn:
        row = conn.execute("UPDATE otps SET attempts = attempts + 1 WHERE id = %s "
                           "RETURNING hash, attempts, expires_at > now() AS live", (key,)).fetchone()
        if row is None:
            return False
        accepted = (hmac.compare_digest(row["hash"], code_hash) and row["live"]
                    and row["attempts"] <= max_attempts)
        if accepted or not row["live"] or row["attempts"] >= max_attempts:
            conn.execute("DELETE FROM otps WHERE id = %s", (key,))
    return accepted
