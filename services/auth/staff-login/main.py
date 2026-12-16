"""Staff sign-in: email and password, checked against the Firestore `staff` collection.

Passwords are stored as Argon2 hashes (scripts/create_staff.py creates accounts).
Five wrong passwords lock the account for 15 minutes. Every failure gives the same
answer, and unknown emails still cost a hash check, so callers cannot tell which
accounts exist.
"""
import time

import functions_framework
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from pydantic import Field

from common import auth, db, ratelimit
from common.errors import Unauthorized
from common.http import Reply, client_ip, endpoint, parse_body
from common.logs import get_logger, mask
from common.models import EMAIL_PATTERN, Strict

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

    ref = db.client().collection("staff").document(email)
    snapshot = ref.get()
    staff = snapshot.to_dict() if snapshot.exists else None
    now = time.time()

    usable = bool(staff) and not staff.get("disabled") and staff.get("locked_until", 0) <= now
    password_ok = _password_ok(staff.get("password_hash", _DUMMY_HASH) if usable else _DUMMY_HASH, body.password)
    if not (usable and password_ok and staff.get("role") in auth.ROLES):
        if staff and usable:
            failures = staff.get("failed_attempts", 0) + 1
            locked = failures >= MAX_FAILURES
            ref.update({
                "failed_attempts": 0 if locked else failures,
                "locked_until": now + LOCK_SECONDS if locked else 0,
            })
        log.warning("Failed staff sign-in for %s", mask(email, keep=6))
        raise Unauthorized(_REJECTED)

    updates = {"failed_attempts": 0, "locked_until": 0, "last_login_at": now}
    if hasher.check_needs_rehash(staff["password_hash"]):
        updates["password_hash"] = hasher.hash(body.password)
    ref.update(updates)
    log.info("Staff sign-in for %s", mask(email, keep=6))
    return Reply(data=auth.issue_staff_token(email, staff["role"]), message="Signed in")
