"""Turn a short text into speech (MP3). Widget sessions only, rate-limited, because every call is billed."""
import functions_framework
from flask import Response
from pydantic import Field

from common import outbound, ratelimit
from common.auth import require_widget
from common.config import env
from common.http import endpoint, parse_body
from common.models import Strict

DEEPGRAM_URL = "https://api.deepgram.com/v1/speak?model=aura-2-thalia-en"
MAX_TEXT_CHARS = 1000


class SpeechRequest(Strict):
    message: str = Field(min_length=1, max_length=MAX_TEXT_CHARS)


@functions_framework.http
@endpoint("POST")
def get_message(req):
    session_id = require_widget(req).subject
    body = parse_body(req, SpeechRequest)
    ratelimit.hit("text-to-speech:session", session_id, limit=20, window=60)
    headers = {"Authorization": f"Token {env('DEEPGRAM_API_KEY')}", "Content-Type": "text/plain"}
    response = outbound.post(DEEPGRAM_URL, data=body.message.encode(), headers=headers, timeout=30)
    outbound.ensure_ok(response, "deepgram")
    return Response(response.content, mimetype="audio/mpeg",
                    headers={"Content-Disposition": "inline; filename=speech.mp3"})
