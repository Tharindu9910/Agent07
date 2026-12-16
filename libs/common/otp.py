"""One-time passcodes: random, stored only as a keyed hash, short-lived, few attempts, single use."""
import hashlib
import hmac
import secrets

from .config import secret
from .errors import BadRequest
from .store import otps

CODE_LENGTH = 6
TTL_SECONDS = 120
MAX_ATTEMPTS = 3
_REJECTED = "Invalid or expired code"


def _hmac(message: str) -> str:
    return hmac.new(secret("OTP_HASH_KEY").encode(), message.encode(), hashlib.sha256).hexdigest()


def _key(phone: str) -> str:
    # The row ID is a keyed hash too, so the table does not list phone numbers.
    return _hmac(f"id:{phone}")


def issue(phone: str) -> str:
    """Create a fresh code for `phone`, replacing any earlier one, and return it for sending."""
    code = f"{secrets.randbelow(10 ** CODE_LENGTH):0{CODE_LENGTH}d}"
    otps.issue(_key(phone), _hmac(f"code:{phone}:{code}"), TTL_SECONDS)
    return code


def verify(phone: str, code: str) -> None:
    """Return if `code` is right; otherwise raise BadRequest. A used or exhausted code is deleted."""
    if not otps.redeem(_key(phone), _hmac(f"code:{phone}:{code}"), MAX_ATTEMPTS):
        raise BadRequest(_REJECTED)
