import time

import jwt
import pytest
from conftest import AGENT_SA, ORIGIN, TASKS_SA, bearer, call, service_token, staff_token, widget_token
from pydantic import BaseModel, ConfigDict

from common import auth, otp, phone, ratelimit
from common.errors import BadRequest, Forbidden, TooManyRequests, Unauthorized
from common.http import Reply, client_ip, endpoint, parse_body


class Headers(dict):
    """Stand-in for a request: auth helpers only read .headers."""

    @property
    def headers(self):
        return self


# ---- widget tokens ----

def test_widget_token_round_trip():
    claims = auth.verify_widget_token(widget_token(), ORIGIN)
    assert claims["sub"] == "session-1" and claims["typ"] == "widget"


@pytest.mark.parametrize("origin", ["https://evil.example", None, ""])
def test_widget_token_rejects_other_origins(origin):
    with pytest.raises(Unauthorized):
        auth.verify_widget_token(widget_token(), origin)


def test_widget_token_rejects_expiry_and_ended_session():
    with pytest.raises(Unauthorized):
        auth.verify_widget_token(widget_token(exp=int(time.time()) - 5), ORIGIN)
    with pytest.raises(Unauthorized, match="Session has ended"):
        auth.verify_widget_token(widget_token(session_expires_at=int(time.time()) - 1), ORIGIN)


def test_widget_token_rejects_wrong_audience_and_type():
    with pytest.raises(Unauthorized):
        auth.verify_widget_token(widget_token(aud="staff"), ORIGIN)
    with pytest.raises(Unauthorized):
        auth.verify_widget_token(widget_token(typ="staff"), ORIGIN)


def test_unsigned_token_is_rejected():
    forged = jwt.encode({"sub": "x"}, key=None, algorithm="none")
    with pytest.raises(Unauthorized):
        auth.verify_widget_token(forged, ORIGIN)
    with pytest.raises(Unauthorized):
        auth.verify_staff_token(forged)


# ---- staff tokens ----

def test_staff_roles():
    req = Headers(bearer(staff_token("agent")))
    assert auth.require_staff(req, roles=("agent", "admin")).role == "agent"
    with pytest.raises(Forbidden):
        auth.require_staff(req, roles=("admin",))


def test_token_types_cannot_be_swapped():
    with pytest.raises(Unauthorized):
        auth.require_staff(Headers(bearer(widget_token())))
    with pytest.raises(Unauthorized):
        auth.verify_widget_token(staff_token(), ORIGIN)
    with pytest.raises(Unauthorized):
        auth.require_staff(Headers(bearer(service_token())))


def test_missing_bearer():
    for headers in ({}, {"Authorization": "Basic abc"}, {"Authorization": "Bearer "}):
        with pytest.raises(Unauthorized):
            auth.require_staff(Headers(headers))


# ---- service tokens ----

def test_service_token_from_allowed_caller():
    assert auth.require_service(Headers(bearer(service_token(TASKS_SA)))).subject == TASKS_SA


@pytest.mark.parametrize("kwargs, error", [
    ({"email": "stranger@project.iam.gserviceaccount.com"}, Forbidden),
    ({"verified": False}, Forbidden),
    ({"audience": "https://other.example"}, Unauthorized),
    ({"issuer": "https://evil.example"}, Unauthorized),
])
def test_service_token_rejections(kwargs, error):
    with pytest.raises(error):
        auth.require_service(Headers(bearer(service_token(**kwargs))))


def test_staff_or_service():
    assert auth.require_staff_or_service(Headers(bearer(service_token()))).kind == "service"
    assert auth.require_staff_or_service(Headers(bearer(staff_token("agent")))).kind == "staff"
    with pytest.raises(Unauthorized):
        auth.require_staff_or_service(Headers(bearer(widget_token())))
    with pytest.raises(Unauthorized):
        auth.require_staff_or_service(Headers(bearer("not-a-jwt")))


# ---- HTTP wrapper ----

class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str


@endpoint("POST")
def sample(req):
    if req.args.get("boom"):
        raise RuntimeError("secret internals")
    if req.args.get("bad"):
        raise BadRequest("nope")
    return Reply(data=parse_body(req, Body).name, message="hi")


def test_cors_only_for_allowed_origins():
    allowed = call(sample, "OPTIONS", headers={"Origin": ORIGIN})
    assert allowed.status_code == 204
    assert allowed.headers["Access-Control-Allow-Origin"] == ORIGIN
    denied = call(sample, "OPTIONS", headers={"Origin": "https://evil.example"})
    assert "Access-Control-Allow-Origin" not in denied.headers


def test_endpoint_errors_are_safe():
    assert call(sample, "GET").status_code == 405
    boom = call(sample, json={"name": "x"}, query={"boom": 1})
    assert boom.status_code == 500 and "secret" not in boom.get_data(as_text=True)
    assert call(sample, json={"name": "x"}, query={"bad": 1}).get_json()["error"] == "nope"
    ok = call(sample, json={"name": "x"})
    assert ok.status_code == 200 and ok.get_json()["data"] == "x"
    assert ok.headers["X-Content-Type-Options"] == "nosniff"


def test_parse_body_refuses_unknown_and_missing_fields():
    assert call(sample, json={"name": "x", "role": "admin"}).status_code == 400
    assert call(sample, json={}).status_code == 400
    assert call(sample, data="not json", headers={"Content-Type": "application/json"}).status_code == 400
    assert call(sample, json={"name": "x" * 70000}).status_code == 413


def test_client_ip_ignores_spoofed_entries(monkeypatch):
    req = Headers({"X-Forwarded-For": "1.1.1.1, 203.0.113.9"})
    req.remote_addr = "10.0.0.1"
    assert client_ip(req) == "203.0.113.9"
    monkeypatch.setenv("TRUSTED_PROXY_HOPS", "1")
    assert client_ip(req) == "1.1.1.1"


# ---- rate limits ----

def test_rate_limit(fake_db):
    for _ in range(3):
        ratelimit.hit("scope", "key", limit=3, window=60)
    with pytest.raises(TooManyRequests) as err:
        ratelimit.hit("scope", "key", limit=3, window=60)
    assert 1 <= int(err.value.headers["Retry-After"]) <= 60
    ratelimit.hit("scope", "other-key", limit=3, window=60)
    stored = str(fake_db.data)
    assert "key" not in stored.replace("other-key", "")  # keys are hashed


# ---- OTP ----

PHONE = "94771234567"


def test_otp_is_single_use_and_hashed(fake_db):
    code = otp.issue(PHONE)
    assert len(code) == 6 and code.isdigit()
    assert code not in str(fake_db.data) and PHONE not in str(fake_db.data)
    otp.verify(PHONE, code)
    with pytest.raises(BadRequest):
        otp.verify(PHONE, code)


def test_otp_attempts_are_limited():
    code = otp.issue(PHONE)
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(otp.MAX_ATTEMPTS):
        with pytest.raises(BadRequest):
            otp.verify(PHONE, wrong)
    with pytest.raises(BadRequest):
        otp.verify(PHONE, code)


def test_otp_expires(monkeypatch):
    code = otp.issue(PHONE)
    later = otp.datetime.now(otp.timezone.utc) + otp.timedelta(seconds=otp.TTL_SECONDS + 1)
    monkeypatch.setattr(otp, "datetime", type("FrozenClock", (otp.datetime,), {"now": staticmethod(lambda tz=None: later)}))
    with pytest.raises(BadRequest):
        otp.verify(PHONE, code)


def test_new_otp_replaces_old():
    first = otp.issue(PHONE)
    second = otp.issue(PHONE)
    if first != second:
        with pytest.raises(BadRequest):
            otp.verify(PHONE, first)
    otp.verify(PHONE, second)


# ---- phone numbers ----

@pytest.mark.parametrize("raw", ["0771234567", "771234567", "+94 77 123 4567", "94771234567"])
def test_phone_normalize(raw):
    assert phone.normalize(raw) == PHONE


@pytest.mark.parametrize("raw", ["", "123", "0991234567", "+1 555 123 4567", "94771234567890"])
def test_phone_rejects(raw):
    with pytest.raises(BadRequest):
        phone.normalize(raw)


def test_agent_caller_constant():
    assert AGENT_SA in auth.env_list("ALLOWED_CALLERS")
