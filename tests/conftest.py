"""Shared test setup: settings, a real PostgreSQL test database, fake HTTP and token factories.

The tests need the database from docker-compose.yml:  docker compose up -d --build postgres
"""
import importlib.util
import json
import os
import sys
import time
import uuid
from pathlib import Path

import flask
import jwt
import psycopg
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat
from psycopg.conninfo import conninfo_to_dict

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "libs"))
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "services" / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))

ORIGIN = "https://shop.example"
AUDIENCE = "https://service.example"
CALLERS = ("agent", "send-message", "whatsapp-worker", "otp-send")

# The app role, as the services use it (point at port 6432 to test through PgBouncer),
# and the schema owner for setup. Every table in this database is emptied between tests.
DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL", "postgresql://neoji_app:neoji_app_local@127.0.0.1:5432/neoji_test")
OWNER_URL = os.environ.get(
    "TEST_MIGRATIONS_DATABASE_URL", "postgresql://neoji_owner:neoji_owner_local@127.0.0.1:5432/neoji_test")

from service_keys import public_jwk  # noqa: E402

# A key per service. "stranger" has a registered key but is not an allowed caller.
KEYS = {name: Ed25519PrivateKey.generate() for name in (*CALLERS, "stranger")}
JWKS = json.dumps({"keys": [public_jwk(name, f"{name}-1", key) for name, key in KEYS.items()]})


def private_pem(key) -> str:
    return key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()).decode()


os.environ.update({
    "JWT_SECRET": "w" * 40,
    "STAFF_JWT_SECRET": "s" * 64,
    "OTP_HASH_KEY": "o" * 40,
    "JWT_ISSUER": "test-issuer",
    "ALLOWED_ORIGINS": f"{ORIGIN},https://admin.example",
    "SERVICE_AUDIENCE": AUDIENCE,
    "ALLOWED_CALLERS": ",".join(CALLERS),
    "SERVICE_PUBLIC_KEYS": JWKS,
    # Outgoing calls in the tests are signed as this service.
    "SERVICE_NAME": "agent",
    "SERVICE_KEY_ID": "agent-1",
    "SERVICE_SIGNING_KEY": private_pem(KEYS["agent"]),
    "AGENT_URL": "https://agent.example/chat",
    "WEBSOCKET_SERVER_URL": "https://realtime.example/push-message",
    "SMS_SENDER_URL": "https://sms-sender.example/",
    "OTP_SEND_URL": "https://otp-send.example/",
    "OTP_VALIDATE_URL": "https://otp-validate.example/",
    "SMS_API_URL": "https://sms.example/api",
    "SMS_SENDER_ID": "Support",
    "OTP_USER": "sms-user",
    "OTP_PASSWORD": "sms-password",
    "WHATSAPP_ACCESS_TOKEN": "wa-access-token",
    "WHATSAPP_VERIFY_TOKEN": "wa-verify-token",
    "WHATSAPP_APP_SECRET": "a" * 32,
    "WHATSAPP_PHONE_NUMBER_ID": "123456789",
    "WHATSAPP_BUSINESS_NUMBER": "94770000000",
    "DEEPGRAM_API_KEY": "dg-key",
    # Overrides any DATABASE_URL in the shell, so tests never touch development data.
    "DATABASE_URL": DATABASE_URL,
    "DB_POOL_MAX": "20",
})

from common import auth, outbound  # noqa: E402
from common.store import pool  # noqa: E402
from database import Database  # noqa: E402
from fakes import FakeHttp  # noqa: E402
from migrate import migrate  # noqa: E402

@pytest.fixture(scope="session")
def _database():
    for url in (DATABASE_URL, OWNER_URL):
        if not conninfo_to_dict(url).get("dbname", "").endswith("_test"):
            pytest.exit("Refusing to run: the test database name must end in _test", returncode=1)
    try:
        migrate(OWNER_URL)
        direct = Database(OWNER_URL)
    except psycopg.OperationalError as err:
        pytest.exit(f"The tests need PostgreSQL: docker compose up -d --build postgres\n{err}", returncode=1)
    yield direct
    pool.close()
    direct.close()


@pytest.fixture(autouse=True)
def database(_database):
    _database.empty()
    return _database


@pytest.fixture(autouse=True)
def http(monkeypatch):
    fake = FakeHttp()
    monkeypatch.setattr(outbound.requests, "post", fake)
    return fake


def widget_token(origin=ORIGIN, session="session-1", **claims):
    token = auth.issue_widget_token(session, origin)["access_token"]
    if not claims:
        return token
    payload = jwt.decode(token, options={"verify_signature": False})
    payload.update(claims)
    return jwt.encode(payload, os.environ["JWT_SECRET"], algorithm="HS256")


def staff_token(role="admin", sub="staff@example.com"):
    return auth.issue_staff_token(sub, role)["access_token"]


def service_token(service="agent", audience=AUDIENCE, *, key=None, kid=None, algorithm="EdDSA", **claims):
    """A service's token, with any part replaced to build a bad one. A claim set to None is left out."""
    now = int(time.time())
    body = {"iss": service, "sub": service, "aud": audience, "typ": "service",
            "iat": now, "exp": now + 60, "jti": uuid.uuid4().hex, **claims}
    return jwt.encode({name: value for name, value in body.items() if value is not None},
                      key or KEYS[service], algorithm=algorithm, headers={"kid": kid or f"{service}-1"})


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def load_service(relative: str):
    """Import services/<relative>/main.py under a unique module name."""
    name = "svc_" + relative.replace("/", "_").replace("-", "_")
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, ROOT / "services" / relative / "main.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


_app = flask.Flask("tests")


def call(handler, method="POST", json=None, headers=None, query=None, data=None):
    with _app.test_request_context("/", method=method, json=json, data=data,
                                   headers=headers or {}, query_string=query):
        return _app.make_response(handler(flask.request))
