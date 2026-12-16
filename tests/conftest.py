"""Shared test setup: settings, a real PostgreSQL test database, fake HTTP and token factories.

The tests need the database from docker-compose.yml:  docker compose up -d --build postgres
"""
import importlib.util
import os
import sys
import time
import types
from pathlib import Path

import flask
import jwt
import psycopg
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from psycopg.conninfo import conninfo_to_dict

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "libs"))
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "services" / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))

ORIGIN = "https://shop.example"
AUDIENCE = "https://service.example"
AGENT_SA = "agent@project.iam.gserviceaccount.com"
TASKS_SA = "tasks@project.iam.gserviceaccount.com"

# The app role, as the services use it (point at port 6432 to test through PgBouncer),
# and the schema owner for setup. Every table in this database is emptied between tests.
DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL", "postgresql://neoji_app:neoji_app_local@127.0.0.1:5432/neoji_test")
OWNER_URL = os.environ.get(
    "TEST_MIGRATIONS_DATABASE_URL", "postgresql://neoji_owner:neoji_owner_local@127.0.0.1:5432/neoji_test")

os.environ.update({
    "JWT_SECRET": "w" * 40,
    "STAFF_JWT_SECRET": "s" * 64,
    "OTP_HASH_KEY": "o" * 40,
    "JWT_ISSUER": "test-issuer",
    "ALLOWED_ORIGINS": f"{ORIGIN},https://admin.example",
    "SERVICE_AUDIENCE": AUDIENCE,
    "ALLOWED_CALLERS": f"{AGENT_SA},{TASKS_SA}",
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
    "WHATSAPP_MIDDLEWARE_URL": "https://middleware.example/",
    "TASKS_INVOKER_SA": TASKS_SA,
    "GCP_PROJECT": "test-project",
    "REGION": "test-region",
    "QUEUE_NAME": "test-queue",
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

_GOOGLE_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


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
    monkeypatch.setattr(outbound, "_id_token", lambda audience: f"id-token-for:{audience}")
    return fake


@pytest.fixture(autouse=True)
def google_keys(monkeypatch):
    keys = types.SimpleNamespace(
        get_signing_key_from_jwt=lambda token: types.SimpleNamespace(key=_GOOGLE_KEY.public_key()))
    monkeypatch.setattr(auth, "_google_keys", lambda: keys)


def widget_token(origin=ORIGIN, session="session-1", **claims):
    token = auth.issue_widget_token(session, origin)["access_token"]
    if not claims:
        return token
    payload = jwt.decode(token, options={"verify_signature": False})
    payload.update(claims)
    return jwt.encode(payload, os.environ["JWT_SECRET"], algorithm="HS256")


def staff_token(role="admin", sub="staff@example.com"):
    return auth.issue_staff_token(sub, role)["access_token"]


def service_token(email=AGENT_SA, audience=AUDIENCE, verified=True, issuer="https://accounts.google.com"):
    now = int(time.time())
    claims = {"iss": issuer, "aud": audience, "email": email, "email_verified": verified,
              "iat": now, "exp": now + 600, "sub": "1234"}
    return jwt.encode(claims, _GOOGLE_KEY, algorithm="RS256", headers={"kid": "test"})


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
