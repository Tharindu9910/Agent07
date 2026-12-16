"""WebSocket sign-in for the FastAPI apps (realtime chat and speech-to-text).

The browser opens the socket without credentials and sends
{"type": "auth", "token": "<widget token>"} as its first message. Tokens stay
out of URLs, which proxies and servers write to their logs.
"""
import asyncio
import json

from starlette.websockets import WebSocket, WebSocketDisconnect

from .auth import verify_widget_token
from .config import env_list
from .errors import HttpError

AUTH_TIMEOUT_SECONDS = 5
POLICY_VIOLATION = 1008


async def accept_widget(ws: WebSocket) -> dict | None:
    """Accept the socket and return the widget token's claims, or close it and return None."""
    origin = ws.headers.get("origin")
    if not origin or origin not in env_list("ALLOWED_ORIGINS"):
        await ws.close(code=POLICY_VIOLATION)
        return None
    await ws.accept()
    try:
        raw = await asyncio.wait_for(ws.receive_text(), AUTH_TIMEOUT_SECONDS)
        message = json.loads(raw)
        if not isinstance(message, dict) or message.get("type") != "auth":
            raise ValueError("first message must be auth")
        return verify_widget_token(str(message.get("token", "")), origin)
    except WebSocketDisconnect:
        return None
    except (asyncio.TimeoutError, ValueError, KeyError, RuntimeError, HttpError):
        await ws.close(code=POLICY_VIOLATION)
        return None
