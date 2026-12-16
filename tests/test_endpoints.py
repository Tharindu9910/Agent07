"""Every HTTP endpoint: who may call it, and what it refuses."""
import hashlib
import hmac
import json
import time

import pytest
from argon2 import PasswordHasher
from conftest import (
    AGENT_SA, AUDIENCE, ORIGIN, TASKS_SA, bearer, call, load_service, service_token, staff_token, widget_token,
)
from fakes import FakeModel

import providers
from common import otp

CUSTOMER = {"nic": "200012345678", "phone_number": "0771234567", "card_number": "4111-0001", "status": "active"}


@pytest.fixture
def customer(database):
    database.add("customers", **CUSTOMER, created_by="internal-note")
    return CUSTOMER


def widget_headers(**extra):
    return {**bearer(widget_token()), "Origin": ORIGIN, **extra}


# (service, function, method, body, query)
ENDPOINTS = {
    "agent-chat": ("agent", "agent_chat", "POST", {"conversation_id": "s1", "message": "hi"}, None),
    "send-message": ("messaging/send-message", "send_message", "POST", {"message": "hi"}, None),
    "text-to-speech": ("speech/text-to-speech", "get_message", "POST", {"message": "hi"}, None),
    "customers-read": ("customers/read", "read_customer_data", "POST", {}, None),
    "customers-add": ("customers/add", "add_customer_data", "POST", {"nic": "199912345678", "phone_number": "0770000000"}, None),
    "customers-edit": ("customers/edit", "edit_customer_data", "POST", {"name": "New Name"}, {"nic": CUSTOMER["nic"]}),
    "customers-delete": ("customers/delete", "remove_customer", "DELETE", None, {"nic": CUSTOMER["nic"]}),
    "customers-admin-read": ("customers/admin-read", "admin_read_customer_data", "POST", {"nic": CUSTOMER["nic"]}, None),
    "customers-admin-edit": ("customers/admin-edit", "admin_edit_customer_data", "POST", {"status": "Blocked"}, {"nic": CUSTOMER["nic"]}),
    "otp-send": ("otp/send", "send_otp", "POST", {"phone_number": "0771234567"}, None),
    "otp-validate": ("otp/validate", "validate_otp", "POST", {"phone_number": "0771234567", "otp": "123456"}, None),
    "otp-send-sms": ("otp/send-sms", "send_sms_otp", "POST", {"phone_number": "94771234567", "otp": "123456"}, None),
    "whatsapp-send": ("whatsapp/send", "send_whatsapp_msg", "POST", {"receiver_number": "94771234567", "msg_body": "hi"}, None),
    "whatsapp-middleware": ("whatsapp/middleware", "whatsapp_midleware_api", "POST", {"receiver_number": "94771234567", "msg_text": "hi"}, None),
}

# Which credential each endpoint accepts. Anything else must be refused.
ACCEPTS = {
    "send-message": "widget", "text-to-speech": "widget",
    "customers-read": "agent", "customers-add": "agent", "customers-edit": "agent",
    "customers-delete": "admin", "customers-admin-edit": "admin",
    "customers-admin-read": "admin",
    "otp-send": "agent+service", "otp-validate": "agent+service",
    "otp-send-sms": "service", "agent-chat": "service",
    "whatsapp-send": "agent", "whatsapp-middleware": "service",
}

CREDENTIALS = {
    "none": lambda: {"Origin": ORIGIN},
    "garbage": lambda: {**bearer("garbage"), "Origin": ORIGIN},
    "widget": lambda: widget_headers(),
    "agent": lambda: bearer(staff_token("agent")),
    "admin": lambda: bearer(staff_token("admin")),
    "service": lambda: bearer(service_token()),
    "stranger-service": lambda: bearer(service_token("stranger@project.iam.gserviceaccount.com")),
}


def allowed(endpoint, credential):
    rule = ACCEPTS[endpoint]
    if credential == "admin" and "agent" in rule:
        return True  # admins can do what agents can
    return credential in rule.split("+")


def invoke(endpoint, headers):
    service, function, method, body, query = ENDPOINTS[endpoint]
    handler = getattr(load_service(service), function)
    return call(handler, method, json=body, headers=headers, query=query)


@pytest.fixture
def upstreams(http, monkeypatch):
    monkeypatch.setattr(providers, "get_model", FakeModel)
    http.route("https://agent.example", body={"response": "Hello!"})
    http.route("https://realtime.example", body={"status": "ok"})
    http.route("https://sms-sender.example", body={"success": True})
    http.route("https://sms.example", body={})
    http.route("https://otp-send.example", body={"data": {"masked_phone": "+94771****567"}})
    http.route("https://otp-validate.example", body={"data": {"verified_at": "now"}})
    http.route("https://graph.facebook.com", body={})
    http.route("https://api.deepgram.com", content=b"mp3")
    return http


@pytest.mark.parametrize("endpoint", sorted(ENDPOINTS))
@pytest.mark.parametrize("credential", sorted(CREDENTIALS))
def test_auth_matrix(endpoint, credential, customer, upstreams, monkeypatch):
    if endpoint == "otp-validate":
        monkeypatch.setattr(otp, "verify", lambda phone, code: None)
    response = invoke(endpoint, CREDENTIALS[credential]())
    if allowed(endpoint, credential):
        assert response.status_code == 200, response.get_data(as_text=True)
    else:
        assert response.status_code in (401, 403), (response.status_code, response.get_data(as_text=True))


@pytest.mark.parametrize("endpoint", sorted(ENDPOINTS))
def test_no_wildcard_cors(endpoint):
    response = invoke(endpoint, {"Origin": "https://evil.example"})
    assert "Access-Control-Allow-Origin" not in response.headers


# ---- tokens ----

def test_issue_token_is_server_chosen_and_origin_bound():
    handler = load_service("auth/issue-token").issue_widget_token
    assert call(handler, headers={"Origin": "https://evil.example"}).status_code == 403
    first = call(handler, json={"session_id": "victim"}, headers={"Origin": ORIGIN}).get_json()["data"]
    from common.auth import verify_widget_token
    assert verify_widget_token(first["access_token"], ORIGIN)["sub"] != "victim"


def test_issue_token_rate_limit():
    handler = load_service("auth/issue-token").issue_widget_token
    headers = {"Origin": ORIGIN, "X-Forwarded-For": "198.51.100.7"}
    codes = [call(handler, headers=headers).status_code for _ in range(31)]
    assert codes[:30] == [200] * 30 and codes[30] == 429


def test_refresh_token():
    handler = load_service("auth/refresh-token").refresh_widget_token
    ok = call(handler, headers=widget_headers())
    assert ok.status_code == 200
    expired_recently = widget_token(exp=int(time.time()) - 60)
    assert call(handler, headers={**bearer(expired_recently), "Origin": ORIGIN}).status_code == 200
    expired_long_ago = widget_token(exp=int(time.time()) - 3600, iat=int(time.time()) - 4000)
    assert call(handler, headers={**bearer(expired_long_ago), "Origin": ORIGIN}).status_code == 401
    assert call(handler, headers={**bearer(widget_token()), "Origin": "https://evil.example"}).status_code == 403
    assert call(handler, headers={**bearer(staff_token()), "Origin": ORIGIN}).status_code == 401


# ---- staff sign-in ----

@pytest.fixture
def staff_account(database):
    database.add("staff", email="agent@example.com", role="agent",
                 password_hash=PasswordHasher().hash("correct horse battery"))


def login(email, password):
    handler = load_service("auth/staff-login").staff_login
    return call(handler, json={"email": email, "password": password}, headers={"Origin": ORIGIN})


def test_staff_login_issues_role_token(staff_account):
    response = login("Agent@Example.com", "correct horse battery")
    assert response.status_code == 200
    from common.auth import verify_staff_token
    claims = verify_staff_token(response.get_json()["data"]["access_token"])
    assert claims["role"] == "agent" and claims["sub"] == "agent@example.com"


def test_staff_login_gives_one_answer_for_all_failures(staff_account):
    wrong_password = login("agent@example.com", "nope")
    unknown = login("ghost@example.com", "nope")
    assert wrong_password.status_code == unknown.status_code == 401
    assert wrong_password.get_json() == unknown.get_json()


def test_staff_login_lockout(staff_account):
    for _ in range(5):
        assert login("agent@example.com", "wrong").status_code == 401
    assert login("agent@example.com", "correct horse battery").status_code == 401


def test_disabled_staff_cannot_sign_in(database, staff_account):
    database.run("UPDATE staff SET disabled = true")
    assert login("agent@example.com", "correct horse battery").status_code == 401


# ---- customers ----

def test_customer_writes_refuse_unknown_fields(customer):
    add = load_service("customers/add").add_customer_data
    edit = load_service("customers/edit").edit_customer_data
    agent = bearer(staff_token("agent"))
    assert call(add, json={"nic": "199912345678", "phone_number": "0770000000", "role": "admin"},
                headers=agent).status_code == 400
    assert call(edit, json={"status": "active"}, headers=agent, query={"nic": CUSTOMER["nic"]}).status_code == 400
    assert call(edit, json={}, headers=agent, query={"nic": CUSTOMER["nic"]}).status_code == 400
    assert call(edit, json={"name": "x"}, headers=agent, query={"nic": "../otps/x"}).status_code == 400


def test_customer_add_never_overwrites(customer, database):
    add = load_service("customers/add").add_customer_data
    response = call(add, json={"nic": CUSTOMER["nic"], "phone_number": "0770000000"}, headers=bearer(staff_token()))
    assert response.status_code == 409
    assert database.one("SELECT phone_number FROM customers")["phone_number"] == CUSTOMER["phone_number"]


def test_admin_edit_normalizes_and_limits_status(customer, database):
    edit = load_service("customers/admin-edit").admin_edit_customer_data
    admin = bearer(staff_token("admin"))
    query = {"nic": CUSTOMER["nic"]}
    assert call(edit, json={"status": " Blocked "}, headers=admin, query=query).status_code == 200
    assert database.one("SELECT status FROM customers")["status"] == "blocked"
    assert call(edit, json={"status": "vip"}, headers=admin, query=query).status_code == 400


def test_customer_reads_hide_unlisted_fields(customer):
    listing = call(load_service("customers/read").read_customer_data, json={}, headers=bearer(staff_token("agent")))
    body = json.dumps(listing.get_json())
    assert CUSTOMER["nic"] in body and "created_by" not in body and "internal-note" not in body
    single = load_service("customers/admin-read").admin_read_customer_data
    assert call(single, json={"nic": CUSTOMER["nic"], "fields": ["created_by"]},
                headers=bearer(staff_token())).status_code == 400
    assert call(single, json={"nic": "199900000000"}, headers=bearer(staff_token())).status_code == 404


def test_delete_missing_customer():
    delete = load_service("customers/delete").remove_customer
    assert call(delete, "DELETE", headers=bearer(staff_token()), query={"nic": "199900000000"}).status_code == 404


# ---- OTP ----

def test_otp_flow_binds_session_for_service(http, database):
    http.route("https://sms-sender.example", body={"success": True})
    send = load_service("otp/send").send_otp
    validate = load_service("otp/validate").validate_otp
    agent = bearer(service_token())
    assert call(send, json={"phone_number": "0771234567", "session_id": "chat-1"}, headers=agent).status_code == 200
    code = http.to("https://sms-sender.example")[0]["json"]["otp"]
    assert http.to("https://sms-sender.example")[0]["headers"]["Authorization"].startswith("Bearer id-token-for:")

    wrong = "000000" if code != "000000" else "111111"
    assert call(validate, json={"phone_number": "0771234567", "otp": wrong, "session_id": "chat-1"},
                headers=agent).status_code == 400
    assert not database.all("SELECT 1 FROM verified_sessions")
    assert call(validate, json={"phone_number": "0771234567", "otp": code, "session_id": "chat-1"},
                headers=agent).status_code == 200
    proof = database.one("SELECT phone_number FROM verified_sessions WHERE session_id = %s", "chat-1")
    assert proof["phone_number"] == "94771234567"
    assert call(validate, json={"phone_number": "0771234567", "otp": code}, headers=agent).status_code == 400


def test_staff_cannot_bind_sessions(http):
    http.route("https://sms-sender.example", body={})
    send = load_service("otp/send").send_otp
    assert call(send, json={"phone_number": "0771234567", "session_id": "chat-1"},
                headers=bearer(staff_token("agent"))).status_code == 403


def test_otp_send_limit_per_phone(http):
    http.route("https://sms-sender.example", body={})
    send = load_service("otp/send").send_otp
    codes = [call(send, json={"phone_number": "0771234567"}, headers=bearer(staff_token())).status_code
             for _ in range(4)]
    assert codes == [200, 200, 200, 429]


def test_sms_provider_failure_is_not_leaked(http):
    http.route("https://sms.example", status=500, body={"detail": "provider internals"})
    response = call(load_service("otp/send-sms").send_sms_otp,
                    json={"phone_number": "94771234567", "otp": "123456"}, headers=bearer(service_token()))
    assert response.status_code == 502 and "internals" not in response.get_data(as_text=True)


# ---- messaging ----

def test_send_message_uses_token_session_and_limits(upstreams):
    handler = load_service("messaging/send-message").send_message
    response = call(handler, json={"message": "hi", "conversation_id": "victim"}, headers=widget_headers())
    assert response.status_code == 400
    call(handler, json={"message": "hi"}, headers=widget_headers())
    assert upstreams.to("https://agent.example")[0]["json"]["conversation_id"] == "session-1"
    assert call(handler, json={"message": "x" * 2001}, headers=widget_headers()).status_code == 400
    assert call(handler, json={"message": "hi"},
                headers={**widget_headers(), "Origin": "https://evil.example"}).status_code == 401


def test_send_message_agent_failure(http):
    http.route("https://agent.example", status=500, body={"error": "stack trace"})
    response = call(load_service("messaging/send-message").send_message, json={"message": "hi"},
                    headers=widget_headers())
    assert response.status_code == 502 and "stack" not in response.get_data(as_text=True)


def test_send_message_while_the_agent_is_busy(http):
    http.route("https://agent.example", status=409, body={"error": "busy"})
    response = call(load_service("messaging/send-message").send_message, json={"message": "hi"},
                    headers=widget_headers())
    assert response.status_code == 409 and "send that again" in response.get_json()["error"]


# ---- WhatsApp webhook ----

def signed(body: bytes, secret="a" * 32):
    return {"X-Hub-Signature-256": "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest(),
            "Content-Type": "application/json"}


class FakeTasks:
    def __init__(self):
        self.tasks = {}

    def queue_path(self, *parts):
        return "/".join(parts)

    def task_path(self, *parts):
        return "/".join(parts)

    def create_task(self, parent, task):
        from google.api_core.exceptions import AlreadyExists
        if task["name"] in self.tasks:
            raise AlreadyExists("dup")
        self.tasks[task["name"]] = task


@pytest.fixture
def webhook(monkeypatch, http):
    module = load_service("whatsapp/receive")
    tasks = FakeTasks()
    monkeypatch.setattr(module, "tasks_client", lambda: tasks)
    http.route("https://graph.facebook.com", body={})
    return module, tasks


def webhook_body(message_id="wamid.1", sender="94771234567", age=0):
    return json.dumps({"entry": [{"changes": [{"value": {"messages": [{
        "id": message_id, "from": sender, "type": "text", "timestamp": str(int(time.time()) - age),
        "text": {"body": "hello"}}]}}]}]}).encode()


def test_webhook_rejects_bad_signatures(webhook):
    module, tasks = webhook
    body = webhook_body()
    assert call(module.receive_whatsapp_msg, data=body, headers={"Content-Type": "application/json"}).status_code == 401
    assert call(module.receive_whatsapp_msg, data=body, headers=signed(body, "b" * 32)).status_code == 401
    assert not tasks.tasks


def test_webhook_queues_once_with_oidc(webhook):
    module, tasks = webhook
    body = webhook_body()
    for _ in range(2):
        assert call(module.receive_whatsapp_msg, data=body, headers=signed(body)).status_code == 200
    assert len(tasks.tasks) == 1
    task = next(iter(tasks.tasks.values()))
    assert task["http_request"]["oidc_token"]["service_account_email"] == TASKS_SA


def test_webhook_ignores_stale_and_own_messages(webhook):
    module, tasks = webhook
    for body in (webhook_body(age=3600), webhook_body(sender="94770000000")):
        call(module.receive_whatsapp_msg, data=body, headers=signed(body))
    assert not tasks.tasks


def test_webhook_verification_handshake(webhook):
    module, _ = webhook
    ok = call(module.receive_whatsapp_msg, "GET",
              query={"hub.mode": "subscribe", "hub.verify_token": "wa-verify-token", "hub.challenge": "42"})
    assert ok.status_code == 200 and ok.get_data(as_text=True) == "42"
    bad = call(module.receive_whatsapp_msg, "GET",
               query={"hub.mode": "subscribe", "hub.verify_token": "guess", "hub.challenge": "42"})
    assert bad.status_code == 403


def test_service_token_audience_must_match():
    handler = load_service("otp/send-sms").send_sms_otp
    other = bearer(service_token(AGENT_SA, audience="https://other.example"))
    assert call(handler, json={"phone_number": "94771234567", "otp": "123456"}, headers=other).status_code == 401
    assert AUDIENCE.startswith("https://")
