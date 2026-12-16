"""WhatsApp webhook: verify Meta's signature, then queue each new text message for the worker.

Security:
- POST bodies must carry a valid X-Hub-Signature-256 (HMAC-SHA256 with the app secret).
- The job is keyed by the message ID, so a redelivered or replayed message is queued once.
- Messages older than MAX_AGE_SECONDS are ignored.
- Answering happens elsewhere (apps/whatsapp-worker), so this function returns quickly.
"""
import hashlib
import hmac
import time

import functions_framework
from flask import jsonify

from common import whatsapp
from common.config import env, secret
from common.errors import UpstreamError
from common.logs import get_logger, mask
from common.store import queue

log = get_logger("whatsapp-receive")
MAX_AGE_SECONDS = 15 * 60
MAX_TEXT_CHARS = 4096


def signature_valid(req) -> bool:
    sent = req.headers.get("X-Hub-Signature-256", "")
    key = secret("WHATSAPP_APP_SECRET", min_length=16).encode()
    expected = "sha256=" + hmac.new(key, req.get_data(cache=True), hashlib.sha256).hexdigest()
    return hmac.compare_digest(sent, expected)


def text_messages(payload: dict):
    for entry in payload.get("entry") or []:
        for change in entry.get("changes") or []:
            for message in (change.get("value") or {}).get("messages") or []:
                text = (message.get("text") or {}).get("body")
                if message.get("type", "text") == "text" and text and message.get("id") and message.get("from"):
                    yield message


def enqueue(message: dict) -> None:
    job_id = "wa-" + hashlib.sha256(message["id"].encode()).hexdigest()[:48]
    if not queue.enqueue(job_id, message["from"], message["text"]["body"][:MAX_TEXT_CHARS]):
        log.info("Duplicate delivery of a message from %s ignored", mask(message["from"]))


@functions_framework.http
def receive_whatsapp_msg(req):
    if req.method == "GET":
        challenge = req.args.get("hub.challenge", "")
        token = req.args.get("hub.verify_token", "")
        if req.args.get("hub.mode") == "subscribe" and hmac.compare_digest(token, env("WHATSAPP_VERIFY_TOKEN")):
            return challenge, 200, {"Content-Type": "text/plain"}
        return "Verification failed", 403

    if req.method != "POST":
        return "Method Not Allowed", 405
    if not signature_valid(req):
        log.warning("Rejected webhook call with a bad signature")
        return "Invalid signature", 401

    payload = req.get_json(silent=True) or {}
    business_number = env("WHATSAPP_BUSINESS_NUMBER").lstrip("+")
    for message in text_messages(payload):
        if message["from"] == business_number:
            continue
        if time.time() - int(message.get("timestamp", 0)) > MAX_AGE_SECONDS:
            log.info("Stale message from %s ignored", mask(message["from"]))
            continue
        try:
            whatsapp.mark_read_and_typing(message["id"])
        except UpstreamError:
            pass  # a missing typing indicator should not drop the message
        enqueue(message)
    return jsonify(status="ok"), 200
