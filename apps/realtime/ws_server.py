"""Realtime delivery of agent replies to the widget.

- /ws: the widget signs in with its token as the first message (common.ws);
  the socket is closed when the chat session ends.
- /push-message: send-message delivers a reply. Callers need a service
  token (common.service_tokens) and a name listed in ALLOWED_CALLERS.

Connections live in this process, so run a single instance until a shared
pub/sub (such as Redis) is added.
"""
import asyncio
import os
import time

from fastapi import FastAPI, Header, HTTPException, WebSocket
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from common.auth import bearer_token, verify_service_token
from common.errors import HttpError
from common.ws import POLICY_VIOLATION, accept_widget

MAX_SOCKETS_PER_SESSION = 5

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
active_connections: dict[str, set[WebSocket]] = {}


class PushMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_id: str = Field(min_length=1, max_length=128)
    message: str = Field(max_length=20000)


async def _until_disconnect(ws: WebSocket) -> None:
    while (await ws.receive())["type"] != "websocket.disconnect":
        pass  # the widget has nothing to send after signing in


@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket):
    claims = await accept_widget(ws)
    if claims is None:
        return
    session_id = claims["sub"]
    sockets = active_connections.setdefault(session_id, set())
    if len(sockets) >= MAX_SOCKETS_PER_SESSION:
        await ws.close(code=POLICY_VIOLATION)
        return
    sockets.add(ws)
    try:
        await asyncio.wait_for(_until_disconnect(ws), timeout=max(claims["session_expires_at"] - time.time(), 0))
    except asyncio.TimeoutError:
        await ws.close(code=POLICY_VIOLATION)  # session over; the widget must start a new one
    finally:
        sockets.discard(ws)
        if not sockets:
            active_connections.pop(session_id, None)


@app.post("/push-message")
async def push_message(payload: PushMessage, authorization: str = Header(default="")):
    try:
        await run_in_threadpool(verify_service_token, bearer_token({"Authorization": authorization}))
    except HttpError as err:
        raise HTTPException(status_code=err.status, detail=err.message)

    sockets = active_connections.get(payload.session_id)
    if not sockets:
        raise HTTPException(status_code=404, detail="Session not connected")
    await asyncio.gather(*(send_safe(ws, payload.session_id, payload.message) for ws in list(sockets)))
    return {"status": "ok"}


async def send_safe(ws: WebSocket, session_id: str, message: str):
    """Send, and forget the socket if it has died."""
    try:
        await ws.send_text(message)
    except Exception:
        active_connections.get(session_id, set()).discard(ws)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", "8080")), ws_max_size=64 * 1024)
