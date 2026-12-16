"""Widget chat: pass the visitor's message to the agent and push the reply to their socket."""
import functions_framework
from pydantic import Field

from common import outbound, ratelimit
from common.auth import require_widget
from common.config import env
from common.errors import Conflict, UpstreamError
from common.http import Reply, client_ip, endpoint, parse_body
from common.logs import get_logger, mask
from common.models import Strict

log = get_logger("send-message")
MAX_MESSAGE_CHARS = 2000
AGENT_TIMEOUT = 60


class ChatMessage(Strict):
    message: str = Field(min_length=1, max_length=MAX_MESSAGE_CHARS)


@functions_framework.http
@endpoint("POST")
def send_message(req):
    session_id = require_widget(req).subject
    body = parse_body(req, ChatMessage)
    ratelimit.hit("send-message:session", session_id, limit=20, window=60)
    ratelimit.hit("send-message:ip", client_ip(req), limit=60, window=60)

    # The conversation ID comes from the signed token, never from the request body.
    agent = outbound.call_service(
        env("AGENT_URL"), {"conversation_id": session_id, "message": body.message}, timeout=AGENT_TIMEOUT)
    if agent.status_code == 409:
        raise Conflict("Still answering your last message. Please send that again in a moment.")
    reply = outbound.ok_json(agent, "agent").get("response")
    if not isinstance(reply, str):
        log.error("Agent reply had no text response")
        raise UpstreamError()

    try:
        push = outbound.call_service(env("WEBSOCKET_SERVER_URL"), {"session_id": session_id, "message": reply})
        outbound.ok_json(push, "realtime")
    except UpstreamError:
        log.warning("Could not push reply to session %s", mask(session_id))

    return Reply(data=reply, message="Success")
