"""Fixed-window rate limits stored in PostgreSQL, so they hold across instances.

Keys are hashed before storage: no phone number or IP address is written.
scripts/db_maintenance.py clears old windows.
"""
import hashlib
import time
from datetime import datetime, timezone

from .errors import TooManyRequests
from .store import ratelimits


def hit(scope: str, key: str, *, limit: int, window: int) -> None:
    """Count one request for (scope, key); raise TooManyRequests past `limit` per `window` seconds."""
    now = int(time.time())
    bucket = now // window
    window_end = (bucket + 1) * window
    doc_id = hashlib.sha256(f"{scope}:{key}:{window}:{bucket}".encode()).hexdigest()
    if ratelimits.hit(doc_id, datetime.fromtimestamp(window_end, tz=timezone.utc)) > limit:
        raise TooManyRequests(retry_after=window_end - now)
