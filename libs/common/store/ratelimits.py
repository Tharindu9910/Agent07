"""Fixed-window counters, shared by every instance."""
from datetime import datetime

from .pool import fetch_one


def hit(key: str, expires_at: datetime) -> int:
    """Count one request against `key` and return the count so far."""
    return fetch_one("""
        INSERT INTO rate_limits (id, count, expires_at) VALUES (%s, 1, %s)
        ON CONFLICT (id) DO UPDATE SET count = rate_limits.count + 1
        RETURNING count
    """, (key, expires_at))["count"]
