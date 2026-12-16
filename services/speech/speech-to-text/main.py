"""Live speech-to-text over a WebSocket, relayed to Deepgram.

The socket signs in like the chat socket (common.ws). Each session is capped in
length and audio volume, because every second is billed.
"""
import asyncio
import os
import time

from deepgram import DeepgramClient, LiveOptions, LiveTranscriptionEvents
from fastapi import FastAPI, WebSocket, WebSocketDisconnect

from common import ratelimit
from common.config import env
from common.errors import TooManyRequests
from common.ws import POLICY_VIOLATION, accept_widget

MAX_SECONDS = 5 * 60
MAX_BYTES = 10 * 1024 * 1024

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


@app.websocket("/listen")
async def listen(websocket: WebSocket):
    claims = await accept_widget(websocket)
    if claims is None:
        return
    try:
        await asyncio.to_thread(ratelimit.hit, "speech-to-text:session", claims["sub"], limit=10, window=3600)
    except TooManyRequests:
        await websocket.close(code=POLICY_VIOLATION)
        return

    connection = DeepgramClient(env("DEEPGRAM_API_KEY")).listen.asyncwebsocket.v("1")

    async def on_transcript(_client, result, **_):
        sentence = result.channel.alternatives[0].transcript
        if sentence:
            await websocket.send_text(sentence)

    connection.on(LiveTranscriptionEvents.Transcript, on_transcript)
    options = LiveOptions(model="nova-2", language="en-US", smart_format=True, encoding="linear16", sample_rate=16000)
    if await connection.start(options) is False:
        await websocket.close()
        return

    deadline = time.monotonic() + MAX_SECONDS
    received = 0
    try:
        while time.monotonic() < deadline:
            chunk = await asyncio.wait_for(websocket.receive_bytes(), deadline - time.monotonic())
            received += len(chunk)
            if received > MAX_BYTES:
                break
            await connection.send(chunk)
    except (WebSocketDisconnect, asyncio.TimeoutError, KeyError):
        pass
    finally:
        await connection.finish()
        try:
            await websocket.close()
        except RuntimeError:
            pass  # the browser already closed it


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", "8080")), ws_max_size=64 * 1024)
