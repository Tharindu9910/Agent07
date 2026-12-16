"""Check a one-time passcode. Staff, or the agent's service account.

When the agent passes a session_id, a correct code also marks that chat session
as verified for this phone number. Agent tools that change data require it
(see services/agent-tools/tools.py).
"""
from datetime import datetime, timedelta, timezone

import functions_framework
from pydantic import Field

from common import db, otp, phone
from common.auth import require_staff_or_service
from common.errors import Forbidden
from common.http import Reply, endpoint, parse_body
from common.models import SESSION_PATTERN, Strict

VERIFIED_SESSION_TTL = 15 * 60


class ValidateOtp(Strict):
    phone_number: str = Field(max_length=32)
    otp: str = Field(pattern=rf"^\d{{{otp.CODE_LENGTH}}}$")
    session_id: str | None = Field(None, pattern=SESSION_PATTERN)


@functions_framework.http
@endpoint("POST")
def validate_otp(req):
    caller = require_staff_or_service(req)
    body = parse_body(req, ValidateOtp)
    if body.session_id and caller.kind != "service":
        raise Forbidden("Only the agent can verify a chat session")
    number = phone.normalize(body.phone_number)
    otp.verify(number, body.otp)

    now = datetime.now(timezone.utc)
    if body.session_id:
        db.client().collection("verified_sessions").document(body.session_id).set({
            "phone_number": number,
            "verified_at": now,
            "expires_at": now + timedelta(seconds=VERIFIED_SESSION_TTL),
        })
    return Reply(message="OTP validated", data={"verified_at": now.isoformat()})
