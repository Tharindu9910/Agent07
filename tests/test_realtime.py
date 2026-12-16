import json
import sys
import time

import pytest
from conftest import ORIGIN, ROOT, bearer, service_token, staff_token, widget_token
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

sys.path.insert(0, str(ROOT / "apps" / "realtime"))
import ws_server  # noqa: E402

from common import ws as ws_auth  # noqa: E402


@pytest.fixture
def client():
    ws_server.active_connections.clear()
    return TestClient(ws_server.app)


def sign_in(socket, token):
    socket.send_text(json.dumps({"type": "auth", "token": token}))


def test_signed_in_socket_receives_pushed_messages(client):
    with client.websocket_connect("/ws", headers={"origin": ORIGIN}) as socket:
        sign_in(socket, widget_token())
        deadline = time.time() + 2  # the server registers the socket asynchronously
        while "session-1" not in ws_server.active_connections and time.time() < deadline:
            time.sleep(0.01)
        response = client.post("/push-message", json={"session_id": "session-1", "message": "Hello"},
                               headers=bearer(service_token()))
        assert response.status_code == 200
        assert socket.receive_text() == "Hello"


@pytest.mark.parametrize("token", ["garbage", staff_token(), widget_token(origin="https://evil.example")])
def test_bad_tokens_are_refused(client, token):
    with client.websocket_connect("/ws", headers={"origin": ORIGIN}) as socket:
        sign_in(socket, token)
        with pytest.raises(WebSocketDisconnect) as closed:
            socket.receive_text()
    assert closed.value.code == 1008


def test_first_message_must_be_auth(client):
    with client.websocket_connect("/ws", headers={"origin": ORIGIN}) as socket:
        socket.send_text("hello")
        with pytest.raises(WebSocketDisconnect) as closed:
            socket.receive_text()
    assert closed.value.code == 1008


def test_silent_socket_times_out(client, monkeypatch):
    monkeypatch.setattr(ws_auth, "AUTH_TIMEOUT_SECONDS", 0.05)
    with client.websocket_connect("/ws", headers={"origin": ORIGIN}) as socket:
        with pytest.raises(WebSocketDisconnect) as closed:
            socket.receive_text()
    assert closed.value.code == 1008


def test_unknown_origin_is_refused(client):
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws", headers={"origin": "https://evil.example"}) as socket:
            socket.receive_text()


def test_token_in_url_is_not_accepted(client, monkeypatch):
    monkeypatch.setattr(ws_auth, "AUTH_TIMEOUT_SECONDS", 0.05)
    with client.websocket_connect(f"/ws?token={widget_token()}", headers={"origin": ORIGIN}) as socket:
        with pytest.raises(WebSocketDisconnect):
            socket.receive_text()  # the URL token is ignored; no auth message arrives, so it closes


@pytest.mark.parametrize("headers, status", [
    ({}, 401),
    (bearer("garbage"), 401),
    (bearer(widget_token()), 401),
    (bearer(service_token("stranger@project.iam.gserviceaccount.com")), 403),
    (bearer(service_token()), 404),  # allowed caller, but nobody is connected
])
def test_push_requires_allowed_service(client, headers, status):
    response = client.post("/push-message", json={"session_id": "nobody", "message": "x"}, headers=headers)
    assert response.status_code == status


def test_push_refuses_unknown_fields(client):
    response = client.post("/push-message", json={"session_id": "s", "message": "x", "extra": 1},
                           headers=bearer(service_token()))
    assert response.status_code == 422


def test_api_docs_are_disabled(client):
    assert client.get("/docs").status_code == 404
    assert client.get("/openapi.json").status_code == 404
