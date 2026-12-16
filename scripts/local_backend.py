"""The widget's backend in one process, without any cloud account.

    python scripts/local_backend.py               # scripted model: no API key, no cost
    python scripts/local_backend.py --llm         # the real model (OPENAI_API_KEY, billed per use)
    python scripts/local_backend.py --whatsapp    # also answer WhatsApp messages

Then start the widget (apps/widget: npm run dev) with
VITE_API_BASE=http://localhost:8081 and VITE_WS_BASE=ws://localhost:8080
(and VITE_VOICE=on for the microphone and read-aloud buttons).

Serves, on the real handlers:
- http://localhost:8081/issue-token, /refresh-token, /send-message and /text-to-speech
- ws://localhost:8080/ws, the realtime server, and ws://localhost:8080/listen, speech-to-text
- with --whatsapp, http://localhost:8081/whatsapp (Meta's webhook) and the WhatsApp worker

Keys come from .env (see local_agent.py). Voice answers "not available" until
DEEPGRAM_API_KEY is set. --whatsapp needs the WHATSAPP_ settings and a public
HTTPS address for the webhook that forwards to port 8081.

It uses PostgreSQL, as in local_agent.py (start and migrate it first). Faked:
the OTP services run in-process and print the code here, and service-to-service
calls are direct function calls instead of HTTP with service tokens.
"""
import asyncio
import importlib.util
import os
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "apps" / "realtime"))
sys.path.insert(0, str(ROOT / "apps" / "whatsapp-worker"))

os.environ.setdefault("JWT_SECRET", "local-only-widget-token-key-not-a-secret")
os.environ.setdefault("ALLOWED_ORIGINS", "http://localhost:5173")
os.environ.setdefault("AGENT_URL", "local://agent")
os.environ.setdefault("WEBSOCKET_SERVER_URL", "local://realtime/push-message")

import flask  # noqa: E402
import uvicorn  # noqa: E402
from werkzeug.serving import make_server  # noqa: E402

import local_agent  # noqa: E402  (database setup, OTP services, models)
import loop as agent_loop  # noqa: E402
import ws_server  # noqa: E402
from common import outbound  # noqa: E402
from common.config import ConfigError  # noqa: E402
from common.errors import HttpError  # noqa: E402
from fakes import FakeResponse  # noqa: E402

API_PORT, WS_PORT = 8081, 8080
state = {}


def load_handler(relative: str, name: str):
    """A function from services/<relative>/main.py, imported under a unique module name."""
    module_name = "svc_" + relative.replace("/", "_").replace("-", "_")
    spec = importlib.util.spec_from_file_location(module_name, ROOT / "services" / relative / "main.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return getattr(module, name)


# ---- service-to-service calls, in-process ----

async def _push(session_id: str, message: str) -> bool:
    sockets = ws_server.active_connections.get(session_id)
    if not sockets:
        return False
    await asyncio.gather(*(ws_server.send_safe(ws, session_id, message) for ws in list(sockets)))
    return True


def local_call(url: str, payload: dict, **kwargs) -> FakeResponse:
    if url == os.environ["AGENT_URL"]:
        print(f"\nvisitor> {payload['message']}")
        try:
            reply = agent_loop.run_turn(payload["conversation_id"], payload["message"], state["model"])
        except HttpError as err:
            print(f"agent> [error {err.status}] {err.message}")
            return FakeResponse(err.status, {"error": err.message})
        print(f"agent> {reply}")
        return FakeResponse(200, {"response": reply})
    if url == os.environ["WEBSOCKET_SERVER_URL"]:
        delivered = asyncio.run_coroutine_threadsafe(
            _push(payload["session_id"], payload["message"]), state["loop"]).result(10)
        return FakeResponse(200 if delivered else 404, {"status": "ok" if delivered else "not connected"})
    return local_agent.local_service(url, payload, **kwargs)


outbound.call_service = local_call


# ---- the HTTP functions ----

api = flask.Flask("local-api")
for path, service, function in [
    ("issue-token", "auth/issue-token", "issue_widget_token"),
    ("refresh-token", "auth/refresh-token", "refresh_widget_token"),
    ("send-message", "messaging/send-message", "send_message"),
    ("text-to-speech", "speech/text-to-speech", "get_message"),
]:
    handler = load_handler(service, function)
    api.add_url_rule(f"/{path}", path, lambda handler=handler: handler(flask.request), methods=["POST", "OPTIONS"])

ws_server.app.add_api_websocket_route("/listen", load_handler("speech/speech-to-text", "listen"))

WHATSAPP_SETTINGS = ("WHATSAPP_ACCESS_TOKEN", "WHATSAPP_APP_SECRET", "WHATSAPP_VERIFY_TOKEN",
                     "WHATSAPP_PHONE_NUMBER_ID", "WHATSAPP_BUSINESS_NUMBER")


def start_whatsapp() -> threading.Event:
    """Serve Meta's webhook and run the worker in this process. Returns the worker's stop switch."""
    missing = [name for name in WHATSAPP_SETTINGS if not os.environ.get(name)]
    if missing:
        raise SystemExit(f"--whatsapp needs these in .env: {', '.join(missing)}")
    import worker  # apps/whatsapp-worker; its agent calls go through local_call

    receive = load_handler("whatsapp/receive", "receive_whatsapp_msg")
    api.add_url_rule("/whatsapp", "whatsapp", lambda: receive(flask.request), methods=["GET", "POST"])
    stop, wake = threading.Event(), threading.Event()
    threading.Thread(target=worker.run, args=(stop, wake, 2), daemon=True).start()
    threading.Thread(target=worker.listen, args=(stop, wake), daemon=True).start()
    return stop


async def serve() -> None:
    state["loop"] = asyncio.get_running_loop()
    config = uvicorn.Config(ws_server.app, host="127.0.0.1", port=WS_PORT, ws_max_size=64 * 1024, log_level="warning")
    await uvicorn.Server(config).serve()


def main():
    try:
        state["model"] = local_agent.real_model() if "--llm" in sys.argv[1:] else local_agent.ScriptedModel()
    except ConfigError as err:
        raise SystemExit(str(err))
    local_agent.prepare_database()
    whatsapp = start_whatsapp() if "--whatsapp" in sys.argv[1:] else None
    http = make_server("127.0.0.1", API_PORT, api, threaded=True)
    threading.Thread(target=http.serve_forever, daemon=True).start()

    customer = local_agent.CUSTOMER
    print(f"Local backend, model {state['model'].name}")
    print(f"  API       http://localhost:{API_PORT}  (issue-token, refresh-token, send-message)")
    print(f"  Realtime  ws://localhost:{WS_PORT}/ws, speech-to-text ws://localhost:{WS_PORT}/listen")
    print(f"  Voice     {'on (Deepgram)' if os.environ.get('DEEPGRAM_API_KEY') else 'off until DEEPGRAM_API_KEY is set'}")
    print(f"  WhatsApp  {f'webhook http://localhost:{API_PORT}/whatsapp, worker running' if whatsapp else 'off (--whatsapp)'}")
    print(f"  Widget origin allowed: {os.environ['ALLOWED_ORIGINS']}")
    print(f"  Test customer: phone {customer['phone_number']}, card {customer['card_number']}, NIC {customer['nic']}")
    print("Passcodes are printed here. Ctrl+C stops.")
    try:
        asyncio.run(serve())
    except KeyboardInterrupt:
        pass
    finally:
        if whatsapp:
            whatsapp.set()
        http.shutdown()


if __name__ == "__main__":
    main()
