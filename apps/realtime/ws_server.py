import hmac
import os
from fastapi import FastAPI, Header, HTTPException, WebSocket, WebSocketDisconnect, status
from fastapi.middleware.cors import CORSMiddleware
from typing import List
import uvicorn
from typing import Dict
import jwt
import asyncio

app = FastAPI()
clients: List[WebSocket] = []
active_connections: Dict[str, WebSocket] = {}

JWT_SECRET = os.environ["JWT_SECRET"]
JWT_ALG = "HS256"
ALLOWED_ORIGINS = os.environ["ALLOWED_ORIGINS"].split(",")
PUSH_TOKEN = os.environ["PUSH_TOKEN"]
if not PUSH_TOKEN:
    raise RuntimeError("PUSH_TOKEN must not be empty")

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

def decode_jwt(token: str):
    try:
        decoded = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALG])
        return decoded
    except jwt.ExpiredSignatureError:
        raise ValueError("TOKEN_EXPIRED")
    except jwt.InvalidTokenError:
        raise ValueError("INVALID_TOKEN")

@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket):
    token = ws.query_params.get("token")
    origin = ws.headers.get("origin")
    if not token:
        await ws.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    try:
        payload = decode_jwt(token)
        if payload.get("origin") != origin:
            await ws.close(code=status.WS_1008_POLICY_VIOLATION)
            return
        session_id = payload.get("sub")

        if not session_id:
            raise ValueError("No sub in payload")
    except Exception as e:
        await ws.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    await ws.accept()
    active_connections.setdefault(session_id, set()).add(ws)
    try:
        while True:
            data = await ws.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        if session_id in active_connections:
            active_connections[session_id].discard(ws)
            if not active_connections[session_id]:
                active_connections.pop(session_id, None)

@app.post("/push-message")
async def push_message(payload: dict, authorization: str = Header(default="")):
    if not hmac.compare_digest(authorization.encode(), f"Bearer {PUSH_TOKEN}".encode()):
        raise HTTPException(status_code=401, detail="Unauthorized")

    session_id = payload.get("session_id")
    message = payload.get("message", "")

    sockets = active_connections.get(session_id)

    if not sockets:
        return {"error": "User not connected", "code": 404}

    tasks = [send_safe(ws, session_id, message) for ws in list(sockets)]
    await asyncio.gather(*tasks)

    return {"status": "ok"}

async def send_safe(ws: WebSocket, session_id: str, message: str):
    """Helper to send messages and cleanup if the socket is dead."""
    try:
        await ws.send_text(str(message))
    except Exception:
        if session_id in active_connections:
            active_connections[session_id].discard(ws)

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8080)
