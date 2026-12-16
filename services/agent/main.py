"""The support agent: answers one customer message, using the guarded tools.

Private: called only by send-message and the WhatsApp middleware.
"""
import functions_framework
from flask import jsonify
from pydantic import Field

import providers
from common.auth import require_service
from common.http import endpoint, parse_body
from common.models import SESSION_PATTERN, Strict
from loop import run_turn

providers.provider_name()  # fail at startup on a bad AGENT_PROVIDER


class AgentMessage(Strict):
    conversation_id: str = Field(pattern=SESSION_PATTERN)
    message: str = Field(min_length=1, max_length=4096)


@functions_framework.http
@endpoint("POST")
def agent_chat(req):
    require_service(req)
    body = parse_body(req, AgentMessage)
    return jsonify({"response": run_turn(body.conversation_id, body.message, providers.get_model())})
