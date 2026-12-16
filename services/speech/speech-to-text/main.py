"""Live speech-to-text: the widget streams microphone audio, Deepgram returns text.

    widget --(16 kHz PCM)--> /listen --> Deepgram --(final transcripts)--> widget

The socket signs in like the chat socket (common.ws). Then the widget sends
binary audio frames, and {"type": "stop"} when the user stops talking; the
server sends back {"type": "transcript", "text": ...} for each finished phrase,
then closes. Each session is capped in length and audio volume, because every
second is billed. The Deepgram key never leaves the server.

Close codes: 1000 done, 1008 refused (sign-in or rate limit), 1013 voice is not
set up (no DEEPGRAM_API_KEY) or Deepgram is unreachable.
"""
import asyncio
import json
import os
import time

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException

from common import deepgram, ratelimit
from common.errors import ServiceUnavailable, TooManyRequests
from common.logs import get_logger
from common.ws import POLICY_VIOLATION, accept_widget

MAX_SECONDS = 5 * 60
MAX_BYTES = 10 * 1024 * 1024  # 5 minutes of 16 kHz 16-bit audio is 9.6 MB
MAX_FRAME_BYTES = 64 * 1024
FLUSH_SECONDS = 5  # how long to wait for the last words after the user stops
TRY_AGAIN_LATER = 1013

log = get_logger("speech-to-text")
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


async def _close(websocket: WebSocket, code: int = 1000) -> None:
    try:
        await websocket.close(code=code)
    except RuntimeError:
        pass  # the browser already closed it


async def _relay_audio(websocket: WebSocket, upstream) -> None:
    """Browser to Deepgram, until the user stops, a cap is reached or the browser goes."""
    deadline = time.monotonic() + MAX_SECONDS
    received = 0
    try:
        while (remaining := deadline - time.monotonic()) > 0:
            message = await asyncio.wait_for(websocket.receive(), remaining)
            if message["type"] == "websocket.disconnect":
                break
            chunk = message.get("bytes")
            if chunk is None:  # a text frame: the only one we expect is "stop"
                break
            received += len(chunk)
            if len(chunk) > MAX_FRAME_BYTES or received > MAX_BYTES:
                break
            await upstream.send(chunk)
    except (asyncio.TimeoutError, WebSocketDisconnect):
        pass
    # Tells Deepgram to finish the audio it has and then close.
    await upstream.send(json.dumps({"type": "CloseStream"}))


async def _relay_text(websocket: WebSocket, upstream) -> None:
    """Deepgram to browser: only finished phrases, as plain text."""
    async for raw in upstream:
        try:
            result = json.loads(raw)
            if result.get("type") != "Results" or not result.get("is_final"):
                continue
            text = result["channel"]["alternatives"][0]["transcript"].strip()
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            continue
        if text:
            try:
                await websocket.send_text(json.dumps({"type": "transcript", "text": text}))
            except (RuntimeError, WebSocketDisconnect):
                return  # the browser has gone


@app.websocket("/listen")
async def listen(websocket: WebSocket):
    claims = await accept_widget(websocket)
    if claims is None:
        return
    try:
        headers = deepgram.auth_header()
        await asyncio.to_thread(ratelimit.hit, "speech-to-text:session", claims["sub"], limit=10, window=3600)
    except ServiceUnavailable:
        return await _close(websocket, TRY_AGAIN_LATER)
    except TooManyRequests:
        return await _close(websocket, POLICY_VIOLATION)

    try:
        async with connect(deepgram.listen_url(), additional_headers=headers, open_timeout=10,
                           max_size=1024 * 1024) as upstream:
            replies = asyncio.create_task(_relay_text(websocket, upstream))
            try:
                await _relay_audio(websocket, upstream)
                await asyncio.wait_for(asyncio.shield(replies), FLUSH_SECONDS)
            except asyncio.TimeoutError:
                pass
            finally:
                replies.cancel()
    except (OSError, WebSocketException, asyncio.TimeoutError) as err:
        log.warning("Deepgram streaming failed: %s", type(err).__name__)
        return await _close(websocket, TRY_AGAIN_LATER)
    await _close(websocket)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", "8080")), ws_max_size=64 * 1024)
