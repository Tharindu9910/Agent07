"""One-time passcodes: random, stored only as a keyed hash, short-lived, few attempts, single use."""
import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone

from google.api_core.exceptions import NotFound
from google.cloud import firestore

from . import db
from .config import secret
from .errors import BadRequest

CODE_LENGTH = 6
TTL_SECONDS = 120
MAX_ATTEMPTS = 3
COLLECTION = "otps"
_REJECTED = "Invalid or expired code"


def _hmac(message: str) -> str:
    return hmac.new(secret("OTP_HASH_KEY").encode(), message.encode(), hashlib.sha256).hexdigest()


def _ref(phone: str):
    # The document ID is a keyed hash too, so the collection does not list phone numbers.
    return db.client().collection(COLLECTION).document(_hmac(f"id:{phone}"))


def issue(phone: str) -> str:
    """Create a fresh code for `phone`, replacing any earlier one, and return it for sending."""
    code = f"{secrets.randbelow(10 ** CODE_LENGTH):0{CODE_LENGTH}d}"
    _ref(phone).set({
        "hash": _hmac(f"code:{phone}:{code}"),
        "attempts": 0,
        "expires_at": datetime.now(timezone.utc) + timedelta(seconds=TTL_SECONDS),
    })
    return code


def verify(phone: str, code: str) -> None:
    """Return if `code` is right; otherwise raise BadRequest. A used or exhausted code is deleted."""
    ref = _ref(phone)
    try:
        # Counted atomically before comparing, so parallel guesses cannot exceed MAX_ATTEMPTS.
        ref.update({"attempts": firestore.Increment(1)})
    except NotFound:
        raise BadRequest(_REJECTED)
    record = ref.get().to_dict() or {}
    expires_at = record.get("expires_at")
    expired = expires_at is None or expires_at < datetime.now(timezone.utc)
    attempts = record.get("attempts", MAX_ATTEMPTS + 1)
    matches = hmac.compare_digest(record.get("hash", ""), _hmac(f"code:{phone}:{code}"))
    if matches and not expired and attempts <= MAX_ATTEMPTS:
        ref.delete()
        return
    if expired or attempts >= MAX_ATTEMPTS:
        ref.delete()
    raise BadRequest(_REJECTED)
