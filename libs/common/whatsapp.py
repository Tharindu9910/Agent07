"""WhatsApp Cloud API calls shared by the WhatsApp services."""
from .config import env
from .outbound import ensure_ok, post

GRAPH_API = "https://graph.facebook.com/v22.0"


def _messages_url() -> str:
    return f"{GRAPH_API}/{env('WHATSAPP_PHONE_NUMBER_ID')}/messages"


def _headers() -> dict:
    return {"Authorization": f"Bearer {env('WHATSAPP_ACCESS_TOKEN')}", "Content-Type": "application/json"}


def send_text(to: str, text: str) -> None:
    body = {"messaging_product": "whatsapp", "to": to, "type": "text", "text": {"body": text}}
    ensure_ok(post(_messages_url(), json=body, headers=_headers()), "whatsapp-send")


def mark_read_and_typing(message_id: str) -> None:
    body = {"messaging_product": "whatsapp", "status": "read", "message_id": message_id,
            "typing_indicator": {"type": "text"}}
    ensure_ok(post(_messages_url(), json=body, headers=_headers()), "whatsapp-typing")
