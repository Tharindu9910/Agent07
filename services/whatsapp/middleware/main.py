"""Run one queued WhatsApp message through the agent and send the reply.

Private: called only by Cloud Tasks with an OIDC token for TASKS_INVOKER_SA.
"""
import functions_framework
from pydantic import Field

from common import outbound, whatsapp
from common.auth import require_service
from common.config import env
from common.errors import UpstreamError
from common.http import Reply, endpoint, parse_body
from common.models import Strict

AGENT_TIMEOUT = 60


class QueuedMessage(Strict):
    receiver_number: str = Field(pattern=r"^\d{8,15}$")
    msg_text: str = Field(min_length=1, max_length=4096)


@functions_framework.http
@endpoint("POST")
def whatsapp_midleware_api(req):
    require_service(req)
    body = parse_body(req, QueuedMessage)
    # "wa:" keeps WhatsApp conversations apart from widget session IDs.
    payload = {"conversation_id": f"wa:{body.receiver_number}", "message": body.msg_text}
    agent = outbound.call_service(env("AGENT_URL"), payload, timeout=AGENT_TIMEOUT)
    reply = outbound.ok_json(agent, "agent").get("response")
    if not isinstance(reply, str) or not reply:
        raise UpstreamError()
    whatsapp.send_text(body.receiver_number, reply)
    return Reply(message="Success", data={})
