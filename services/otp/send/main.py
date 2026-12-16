"""Send a one-time passcode by SMS. Staff, or the agent's service account."""
import functions_framework
from pydantic import Field

from common import otp, outbound, phone, ratelimit
from common.auth import require_staff_or_service
from common.config import env
from common.errors import Forbidden
from common.http import Reply, endpoint, parse_body
from common.models import SESSION_PATTERN, Strict


class SendOtp(Strict):
    phone_number: str = Field(max_length=32)
    session_id: str | None = Field(None, pattern=SESSION_PATTERN)


@functions_framework.http
@endpoint("POST")
def send_otp(req):
    caller = require_staff_or_service(req)
    body = parse_body(req, SendOtp)
    number = phone.normalize(body.phone_number)
    if body.session_id and caller.kind != "service":
        raise Forbidden("Only the agent can send codes for a chat session")

    ratelimit.hit("otp-send:phone", number, limit=3, window=3600)
    if body.session_id:
        ratelimit.hit("otp-send:session", body.session_id, limit=5, window=3600)
    else:
        ratelimit.hit("otp-send:caller", caller.subject, limit=60, window=3600)

    code = otp.issue(number)
    outbound.ok_json(outbound.call_service(env("SMS_SENDER_URL"), {"phone_number": number, "otp": code}), "sms-sender")
    return Reply(message="OTP sent", data={"masked_phone": phone.masked(number), "expires_in": otp.TTL_SECONDS})
