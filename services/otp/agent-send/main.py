"""Agent-facing wrapper around otp/send. Private: the agent's service account only."""
import functions_framework
from pydantic import Field

from common import outbound, phone
from common.auth import require_service
from common.config import env
from common.http import Reply, endpoint, parse_body
from common.models import SESSION_PATTERN, Strict
from common.relay import relay_errors


class AgentSend(Strict):
    phone_number: str = Field(max_length=32)
    session_id: str = Field(pattern=SESSION_PATTERN)


@functions_framework.http
@endpoint("POST")
def agent_otp_send(req):
    require_service(req)
    body = parse_body(req, AgentSend)
    number = phone.normalize(body.phone_number)
    response = outbound.call_service(env("OTP_SEND_URL"), {"phone_number": number, "session_id": body.session_id})
    data = relay_errors(response, "otp-send").get("data", {})
    return Reply(message="OTP sent", data=data)
