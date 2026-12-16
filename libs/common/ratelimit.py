"""Fixed-window rate limits stored in Firestore, so they hold across instances.

Keys are hashed before storage: no phone number or IP address is written.
Set a Firestore TTL policy on rate_limits.expires_at to clear old windows.
"""
import hashlib
import time
from datetime import datetime, timezone

from google.cloud import firestore

from . import db
from .errors import TooManyRequests

COLLECTION = "rate_limits"


def hit(scope: str, key: str, *, limit: int, window: int) -> None:
    """Count one request for (scope, key); raise TooManyRequests past `limit` per `window` seconds."""
    now = int(time.time())
    bucket = now // window
    window_end = (bucket + 1) * window
    doc_id = hashlib.sha256(f"{scope}:{key}:{window}:{bucket}".encode()).hexdigest()
    ref = db.client().collection(COLLECTION).document(doc_id)
    ref.set(
        {"count": firestore.Increment(1), "expires_at": datetime.fromtimestamp(window_end, tz=timezone.utc)},
        merge=True,
    )
    if (ref.get().get("count") or 0) > limit:
        raise TooManyRequests(retry_after=window_end - now)
