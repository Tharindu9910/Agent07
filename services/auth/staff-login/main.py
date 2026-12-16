"""Staff sign-in: email and password, checked against the `staff` table.

Passwords are stored as Argon2 hashes (scripts/create_staff.py creates accounts).
Five wrong passwords lock the account for 15 minutes. Every failure gives the same
answer, and unknown emails still cost a hash check, so callers cannot tell which
accounts exist.
"""
from datetime import datetime, timezone

import functions_framework
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from pydantic import Field

from common import auth, ratelimit
from common.errors import Unauthorized
from common.http import Reply, client_ip, endpoint, parse_body
from common.logs import get_logger, mask
from common.models import EMAIL_PATTERN, Strict
from common.store import staff as accounts

log = get_logger("staff-login")
hasher = PasswordHasher()
MAX_FAILURES = 5
LOCK_SECONDS = 15 * 60
_DUMMY_HASH = hasher.hash("placeholder-password-for-unknown-accounts")
_REJECTED = "Invalid email or password"


class Login(Strict):
    email: str = Field(pattern=EMAIL_PATTERN, max_length=254)
    password: str = Field(min_length=1, max_length=256)


def _password_ok(stored_hash: str, password: str) -> bool:
    try:
        return hasher.verify(stored_hash, password)
    except (VerificationError, InvalidHashError):
        return False


@functions_framework.http
@endpoint("POST")
def staff_login(req):
    body = parse_body(req, Login)
    email = body.email.lower()
    ratelimit.hit("staff-login:ip", client_ip(req), limit=20, window=900)
    ratelimit.hit("staff-login:email", email, limit=10, window=900)

    staff = accounts.get(email)

    locked_until = staff and staff["locked_until"]
    usable = bool(staff) and not staff["disabled"] and not (locked_until and locked_until > datetime.now(timezone.utc))
    password_ok = _password_ok(staff["password_hash"] if usable else _DUMMY_HASH, body.password)
    if not (usable and password_ok and staff["role"] in auth.ROLES):
        if usable:
            accounts.record_failure(email, MAX_FAILURES, LOCK_SECONDS)
        log.warning("Failed staff sign-in for %s", mask(email, keep=6))
        raise Unauthorized(_REJECTED)

    new_hash = hasher.hash(body.password) if hasher.check_needs_rehash(staff["password_hash"]) else None
    if not accounts.record_success(email, new_hash):
        # Locked or disabled by another request while this password was being checked.
        raise Unauthorized(_REJECTED)
    log.info("Staff sign-in for %s", mask(email, keep=6))
    return Reply(data=auth.issue_staff_token(email, staff["role"]), message="Signed in")
