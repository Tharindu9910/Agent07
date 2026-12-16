"""Agent-facing wrapper around otp/validate. Private: the agent's service account only."""
import functions_framework
from pydantic import Field

from common import outbound, phone
from common.auth import require_service
from common.config import env
from common.http import Reply, endpoint, parse_body
from common.models import SESSION_PATTERN, Strict
from common.relay import relay_errors


class AgentValidate(Strict):
    phone_number: str = Field(max_length=32)
    otp: str = Field(pattern=r"^\d{6}$")
    session_id: str = Field(pattern=SESSION_PATTERN)


@functions_framework.http
@endpoint("POST")
def agent_otp_validate(req):
    require_service(req)
    body = parse_body(req, AgentValidate)
    number = phone.normalize(body.phone_number)
    response = outbound.call_service(
        env("OTP_VALIDATE_URL"), {"phone_number": number, "otp": body.otp, "session_id": body.session_id})
    data = relay_errors(response, "otp-validate").get("data", {})
    return Reply(message="OTP verified", data=data)
