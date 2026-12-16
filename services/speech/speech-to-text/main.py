import os
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from deepgram import (
    DeepgramClient,
    LiveTranscriptionEvents,
    LiveOptions,
)
from deepgram import (
    LiveTranscriptionEvents,
    LiveOptions,
)
from deepgram import AsyncDeepgramClient
import uvicorn

app = FastAPI()
DEEPGRAM_API_KEY = os.environ["DEEPGRAM_API_KEY"]

@app.websocket("/listen")
async def websocket_endpoint(websocket: WebSocket):
    await websocket.accept()

    client = AsyncDeepgramClient(DEEPGRAM_API_KEY)

    dg_connection = client.listen.live.v1

    options = LiveOptions(
        model="nova-2",
        language="en-US",
        smart_format=True,
        encoding="linear16",
        sample_rate=16000,
    )

    async def on_message(self, result, **kwargs):
        sentence = result.channel.alternatives[0].transcript
        if sentence:
            await websocket.send_text(sentence)

    dg_connection.on(LiveTranscriptionEvents.Transcript, on_message)

    if await dg_connection.start(options) is False:
        return

    try:
        while True:
            data = await websocket.receive_bytes()
            await dg_connection.send(data)

    except WebSocketDisconnect:
        pass
    finally:
        await dg_connection.finish()

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)
