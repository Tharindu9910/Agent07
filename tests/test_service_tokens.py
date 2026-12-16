"""Service-to-service tokens: what a receiver accepts, and what it must not."""
import json
import stat
import time

import jwt
import pytest
from conftest import CALLERS, JWKS, KEYS, ORIGIN, bearer, private_pem, service_token, staff_token, widget_token
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

import service_keys
from common import auth, outbound, service_tokens
from common.config import ConfigError
from common.errors import Forbidden, Unauthorized

AUDIENCE = "https://service.example"


@pytest.fixture(autouse=True)
def fresh_cache():
    service_tokens._minted.clear()


def require(token):
    req = type("Request", (), {"headers": bearer(token)})
    return auth.require_service(req)


def test_a_minted_token_is_accepted_by_its_audience():
    principal = require(service_tokens.mint(AUDIENCE))
    assert (principal.kind, principal.subject) == ("service", "agent")
    assert principal.claims["exp"] - principal.claims["iat"] == service_tokens.LIFETIME


def test_every_allowed_service_is_accepted():
    for name in CALLERS:
        assert require(service_token(name)).subject == name


def test_outbound_calls_carry_a_token_for_the_target(http):
    http.route("https://target.example", body={})
    outbound.call_service("https://target.example/path?x=1", {})
    token = http.to("https://target.example")[0]["headers"]["Authorization"].split()[1]
    claims = jwt.decode(token, KEYS["agent"].public_key(), algorithms=["EdDSA"], audience="https://target.example")
    assert claims["iss"] == "agent" and jwt.get_unverified_header(token)["kid"] == "agent-1"


def test_a_caller_outside_the_allow_list_is_forbidden():
    with pytest.raises(Forbidden):
        require(service_token("stranger"))


def test_one_service_cannot_sign_as_another():
    # otp-send's own key, claiming to be the agent.
    with pytest.raises(Unauthorized):
        require(service_token("otp-send", iss="agent", sub="agent"))
    # otp-send's key under the agent's key ID.
    with pytest.raises(Unauthorized):
        require(service_token("agent", key=KEYS["otp-send"]))


@pytest.mark.parametrize("claims", [
    {"audience": "https://other.example"},
    {"typ": "staff"},
    {"typ": None},
    {"aud": None},
    {"jti": None},
    {"sub": "send-message"},
    {"kid": "agent-9"},
    {"exp": int(time.time()) - 30},
    {"exp": int(time.time()) + 3600},  # longer than any receiver allows
    {"iat": int(time.time()) + 120, "exp": int(time.time()) + 180},  # from the future
], ids=str)
def test_bad_claims_are_refused(claims):
    with pytest.raises(Unauthorized):
        require(service_token(**claims))


def test_other_algorithms_are_refused():
    now = int(time.time())
    claims = {"iss": "agent", "sub": "agent", "aud": AUDIENCE, "typ": "service",
              "iat": now, "exp": now + 60, "jti": "x"}
    header = {"kid": "agent-1"}
    forged = [
        jwt.encode(claims, None, algorithm="none", headers=header),
        # The classic confusion: the public key used as a shared secret.
        jwt.encode(claims, json.loads(JWKS)["keys"][0]["x"], algorithm="HS256", headers=header),
        jwt.encode(claims, rsa.generate_private_key(public_exponent=65537, key_size=2048),
                   algorithm="RS256", headers=header),
        jwt.encode(claims, Ed25519PrivateKey.generate(), algorithm="EdDSA", headers=header),
        jwt.encode(claims, KEYS["agent"], algorithm="EdDSA"),  # no kid
    ]
    for token in forged:
        with pytest.raises(Unauthorized):
            require(token)


def test_a_tampered_token_is_refused():
    header, payload, signature = service_tokens.mint(AUDIENCE).split(".")
    other = service_token("send-message").split(".")[1]
    with pytest.raises(Unauthorized):
        require(f"{header}.{other}.{signature}")


def test_token_types_cannot_be_swapped():
    for token in (staff_token(), widget_token()):
        with pytest.raises(Unauthorized):
            require(token)
    with pytest.raises(Unauthorized):
        auth.verify_staff_token(service_token())
    with pytest.raises(Unauthorized):
        auth.verify_widget_token(service_token(), ORIGIN)


def test_two_keys_work_during_a_rotation(monkeypatch):
    new = Ed25519PrivateKey.generate()
    keys = json.loads(JWKS)["keys"] + [service_keys.public_jwk("agent", "agent-2", new)]
    monkeypatch.setenv("SERVICE_PUBLIC_KEYS", json.dumps({"keys": keys}))
    assert require(service_token()).subject == "agent"
    assert require(service_token(key=new, kid="agent-2")).subject == "agent"


@pytest.mark.parametrize("jwks", [
    "not json",
    "{}",
    '{"keys": [{"kty": "RSA"}]}',
    json.dumps({"keys": [json.loads(JWKS)["keys"][0]] * 2}),
    json.dumps({"keys": [{**json.loads(JWKS)["keys"][0], "d": "private"}]}),
])
def test_a_malformed_key_list_is_a_configuration_error(monkeypatch, jwks):
    monkeypatch.setenv("SERVICE_PUBLIC_KEYS", jwks)
    with pytest.raises(ConfigError):
        require(service_token())


def test_a_token_is_reused_until_it_nears_expiry(monkeypatch):
    now = [1_900_000_000]
    monkeypatch.setattr(service_tokens.time, "time", lambda: now[0])
    first = service_tokens.mint(AUDIENCE)
    now[0] += service_tokens.LIFETIME - service_tokens.REUSE_MARGIN - 1
    assert service_tokens.mint(AUDIENCE) == first
    assert service_tokens.mint("https://other.example") != first
    now[0] += 1
    assert service_tokens.mint(AUDIENCE) != first


def test_signing_key_may_be_written_on_one_line(monkeypatch):
    monkeypatch.setenv("SERVICE_SIGNING_KEY", private_pem(KEYS["agent"]).replace("\n", "\\n"))
    assert require(service_tokens.mint(AUDIENCE)).subject == "agent"


@pytest.mark.parametrize("key", ["not a key", ""])
def test_a_bad_signing_key_is_a_configuration_error(monkeypatch, key):
    monkeypatch.setenv("SERVICE_SIGNING_KEY", key)
    with pytest.raises(ConfigError):
        service_tokens.mint(AUDIENCE)


def test_the_key_script_makes_usable_keys(tmp_path, monkeypatch):
    jwk = service_keys.generate("agent", "agent-new", tmp_path)
    key_file = tmp_path / "agent-new.key"
    assert stat.S_IMODE(key_file.stat().st_mode) == 0o600
    with pytest.raises(FileExistsError):
        service_keys.generate("agent", "agent-new", tmp_path)
    with pytest.raises(ValueError):
        service_keys.generate("agent", "../escape", tmp_path)

    (tmp_path / "agent.jwk.json").write_text(json.dumps(jwk))
    monkeypatch.setenv("SERVICE_PUBLIC_KEYS", service_keys.merge([tmp_path / "agent.jwk.json"]))
    monkeypatch.setenv("SERVICE_KEY_ID", "agent-new")
    monkeypatch.setenv("SERVICE_SIGNING_KEY", key_file.read_text())
    assert require(service_tokens.mint(AUDIENCE)).subject == "agent"
