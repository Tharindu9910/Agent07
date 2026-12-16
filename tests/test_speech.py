"""Voice: text-to-speech and the live speech-to-text relay, against a fake Deepgram."""
import asyncio
import json
import threading
from urllib.parse import parse_qs, urlsplit

import pytest
from conftest import ORIGIN, bearer, call, load_service, staff_token, widget_token
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from websockets.asyncio.server import serve

stt = load_service("speech/speech-to-text")

PCM = b"\x00\x01" * 1600  # 0.1 s of 16 kHz audio


class FakeDeepgram:
    """Speaks Deepgram's streaming protocol: audio in, Results out, CloseStream ends it."""

    def __init__(self):
        self.requests, self.audio, self.ready = [], bytearray(), threading.Event()
        self.loop = asyncio.new_event_loop()
        threading.Thread(target=self.loop.run_forever, daemon=True).start()
        asyncio.run_coroutine_threadsafe(self._start(), self.loop).result(5)

    async def _start(self):
        self.server = await serve(self._handle, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]

    async def _handle(self, ws):
        self.requests.append({"path": ws.request.path, "auth": ws.request.headers.get("Authorization")})
        async for message in ws:
            if isinstance(message, bytes):
                self.audio += message
                await ws.send(json.dumps({"type": "Results", "is_final": False,
                                          "channel": {"alternatives": [{"transcript": "hel"}]}}))
            elif json.loads(message).get("type") == "CloseStream":
                for text in ("Hello there.", "", "Block my card."):
                    await ws.send(json.dumps({"type": "Results", "is_final": True,
                                              "channel": {"alternatives": [{"transcript": text}]}}))
                await ws.send(json.dumps({"type": "Metadata"}))
                await ws.close()
                return

    def stop(self):
        self.server.close()
        asyncio.run_coroutine_threadsafe(self.server.wait_closed(), self.loop).result(5)
        self.loop.call_soon_threadsafe(self.loop.stop)


@pytest.fixture
def deepgram(monkeypatch):
    fake = FakeDeepgram()
    monkeypatch.setenv("DEEPGRAM_API_BASE", f"http://127.0.0.1:{fake.port}")
    yield fake
    fake.stop()


@pytest.fixture
def client():
    return TestClient(stt.app)


def open_listen(client, token=None):
    socket = client.websocket_connect("/listen", headers={"origin": ORIGIN})
    return socket, token or widget_token()


def received(socket):
    """Everything the server sends until it closes, and the close code."""
    texts = []
    while True:
        message = socket.receive()
        if message["type"] == "websocket.close":
            return texts, message.get("code")
        texts.append(json.loads(message["text"])["text"])


def test_speech_becomes_text(client, deepgram):
    socket, token = open_listen(client)
    with socket:
        socket.send_text(json.dumps({"type": "auth", "token": token}))
        for _ in range(3):
            socket.send_bytes(PCM)
        socket.send_text(json.dumps({"type": "stop"}))
        texts, code = received(socket)
    assert texts == ["Hello there.", "Block my card."]  # final phrases only, no blanks
    assert code == 1000
    assert bytes(deepgram.audio) == PCM * 3
    [request] = deepgram.requests
    assert request["auth"] == "Token dg-key"
    query = parse_qs(urlsplit(request["path"]).query)
    assert query["encoding"] == ["linear16"] and query["sample_rate"] == ["16000"]


def test_without_a_key_voice_is_off(client, monkeypatch):
    monkeypatch.delenv("DEEPGRAM_API_KEY")
    socket, token = open_listen(client)
    with socket:
        socket.send_text(json.dumps({"type": "auth", "token": token}))
        assert received(socket) == ([], 1013)


def test_deepgram_unreachable(client, monkeypatch):
    monkeypatch.setenv("DEEPGRAM_API_BASE", "http://127.0.0.1:9")
    socket, token = open_listen(client)
    with socket:
        socket.send_text(json.dumps({"type": "auth", "token": token}))
        assert received(socket) == ([], 1013)


@pytest.mark.parametrize("token", ["garbage", staff_token(), widget_token(origin="https://evil.example")])
def test_only_widget_sessions_may_listen(client, deepgram, token):
    socket, _ = open_listen(client)
    with socket:
        socket.send_text(json.dumps({"type": "auth", "token": token}))
        with pytest.raises(WebSocketDisconnect) as closed:
            socket.receive_text()
    assert closed.value.code == 1008
    assert not deepgram.requests


def test_an_oversized_frame_ends_the_stream(client, deepgram):
    socket, token = open_listen(client)
    with socket:
        socket.send_text(json.dumps({"type": "auth", "token": token}))
        socket.send_bytes(PCM)
        socket.send_bytes(b"\x00" * (stt.MAX_FRAME_BYTES + 1))
        texts, code = received(socket)
    assert code == 1000 and bytes(deepgram.audio) == PCM


def test_sessions_per_hour_are_limited(client, deepgram):
    for _ in range(10):
        socket, token = open_listen(client)
        with socket:
            socket.send_text(json.dumps({"type": "auth", "token": token}))
            socket.send_text(json.dumps({"type": "stop"}))
            assert received(socket)[1] == 1000
    socket, token = open_listen(client)
    with socket:
        socket.send_text(json.dumps({"type": "auth", "token": token}))
        assert received(socket) == ([], 1008)


# ---- text-to-speech ----

def speak(message="Hello", **headers):
    handler = load_service("speech/text-to-speech").get_message
    return call(handler, json={"message": message}, headers={**bearer(widget_token()), "Origin": ORIGIN, **headers})


def test_text_becomes_audio(http):
    http.route("https://api.deepgram.com", content=b"mp3-bytes")
    response = speak("Your card is active.")
    assert response.status_code == 200 and response.mimetype == "audio/mpeg"
    assert response.get_data() == b"mp3-bytes"
    [sent] = http.to("https://api.deepgram.com")
    assert sent["headers"]["Authorization"] == "Token dg-key"
    assert sent["data"] == b"Your card is active."


def test_text_to_speech_without_a_key(http, monkeypatch):
    monkeypatch.delenv("DEEPGRAM_API_KEY")
    response = speak()
    assert response.status_code == 503 and response.get_json()["error"] == "Voice is not available right now."
    assert not http.to("https://api.deepgram.com")


def test_deepgram_errors_are_not_passed_on(http):
    http.route("https://api.deepgram.com", status=401, body={"err_msg": "INVALID_AUTH"})
    response = speak()
    assert response.status_code == 502 and "INVALID_AUTH" not in response.get_data(as_text=True)
