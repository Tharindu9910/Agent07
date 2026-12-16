"""Who is calling: a widget session, a staff member or another service.

Three token types, kept apart so one can never stand in for another:

- widget:  HS256, signed with JWT_SECRET, aud "widget", bound to the page origin.
- staff:   HS512, signed with STAFF_JWT_SECRET, aud "staff", carries a role.
- service: a Google-signed ID token (RS256) whose audience is this service's URL
           and whose service account is listed in ALLOWED_CALLERS.

Each check pins its algorithm, audience, issuer and "typ" claim.
"""
import time
import uuid
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Mapping

import jwt

from .config import env, env_list, secret
from .errors import Forbidden, Unauthorized

WIDGET_ALG = "HS256"
STAFF_ALG = "HS512"
SERVICE_ALG = "RS256"
WIDGET_AUDIENCE = "widget"
STAFF_AUDIENCE = "staff"
WIDGET_TOKEN_TTL = 600
WIDGET_SESSION_TTL = 24 * 60 * 60
STAFF_TOKEN_TTL = 30 * 60
ROLES = ("agent", "admin")
GOOGLE_ISSUERS = ["https://accounts.google.com", "accounts.google.com"]
GOOGLE_CERTS_URL = "https://www.googleapis.com/oauth2/v3/certs"

_INVALID = "Invalid or expired token"


@dataclass(frozen=True)
class Principal:
    kind: str  # "widget", "staff" or "service"
    subject: str
    role: str | None = None
    claims: dict = field(default_factory=dict, repr=False)


def _issuer() -> str:
    return env("JWT_ISSUER", "agentic-support-widget")


def bearer_token(headers: Mapping[str, str]) -> str:
    scheme, _, token = (headers.get("Authorization") or "").partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise Unauthorized("Missing bearer token")
    return token.strip()


# ---- widget sessions ----

def issue_widget_token(session_id: str, origin: str, session_expires_at: int | None = None) -> dict:
    now = int(time.time())
    claims = {
        "iss": _issuer(),
        "aud": WIDGET_AUDIENCE,
        "typ": "widget",
        "sub": session_id,
        "origin": origin,
        "scope": ["chat:send"],
        "iat": now,
        "exp": now + WIDGET_TOKEN_TTL,
        "jti": uuid.uuid4().hex,
        "session_expires_at": session_expires_at or now + WIDGET_SESSION_TTL,
    }
    token = jwt.encode(claims, secret("JWT_SECRET"), algorithm=WIDGET_ALG)
    return {"access_token": token, "expires_in": WIDGET_TOKEN_TTL}


def verify_widget_token(token: str, origin: str | None, leeway: int = 0) -> dict:
    try:
        claims = jwt.decode(
            token,
            secret("JWT_SECRET"),
            algorithms=[WIDGET_ALG],
            audience=WIDGET_AUDIENCE,
            issuer=_issuer(),
            leeway=leeway,
            options={"require": ["sub", "exp", "iat", "typ", "origin", "session_expires_at"]},
        )
    except jwt.InvalidTokenError:
        raise Unauthorized(_INVALID)
    if claims["typ"] != "widget" or not origin or claims["origin"] != origin:
        raise Unauthorized(_INVALID)
    if claims["session_expires_at"] <= time.time():
        raise Unauthorized("Session has ended")
    return claims


def require_widget(req) -> Principal:
    claims = verify_widget_token(bearer_token(req.headers), req.headers.get("Origin"))
    return Principal("widget", claims["sub"], claims=claims)


# ---- staff ----

def issue_staff_token(staff_id: str, role: str) -> dict:
    if role not in ROLES:
        raise Forbidden("Unknown role")
    now = int(time.time())
    claims = {
        "iss": _issuer(),
        "aud": STAFF_AUDIENCE,
        "typ": "staff",
        "sub": staff_id,
        "role": role,
        "iat": now,
        "exp": now + STAFF_TOKEN_TTL,
        "jti": uuid.uuid4().hex,
    }
    token = jwt.encode(claims, secret("STAFF_JWT_SECRET", min_length=64), algorithm=STAFF_ALG)
    return {"access_token": token, "expires_in": STAFF_TOKEN_TTL, "role": role}


def verify_staff_token(token: str) -> dict:
    try:
        claims = jwt.decode(
            token,
            secret("STAFF_JWT_SECRET", min_length=64),
            algorithms=[STAFF_ALG],
            audience=STAFF_AUDIENCE,
            issuer=_issuer(),
            options={"require": ["sub", "exp", "iat", "typ", "role"]},
        )
    except jwt.InvalidTokenError:
        raise Unauthorized(_INVALID)
    if claims["typ"] != "staff" or claims["role"] not in ROLES:
        raise Unauthorized(_INVALID)
    return claims


def _staff_principal(token: str, roles) -> Principal:
    claims = verify_staff_token(token)
    if claims["role"] not in roles:
        raise Forbidden("Your role cannot do this")
    return Principal("staff", claims["sub"], role=claims["role"], claims=claims)


def require_staff(req, roles=ROLES) -> Principal:
    return _staff_principal(bearer_token(req.headers), roles)


# ---- services (Google IAM) ----

@lru_cache(maxsize=1)
def _google_keys() -> jwt.PyJWKClient:
    # Caches Google's signing keys, so most checks need no network call.
    return jwt.PyJWKClient(GOOGLE_CERTS_URL, cache_keys=True, lifespan=3600)


def verify_service_token(token: str) -> dict:
    """Accept a Google ID token minted for this service by an allowed service account.

    SERVICE_AUDIENCE is this service's base URL; outbound.call_service mints
    tokens with the same value.
    """
    try:
        key = _google_keys().get_signing_key_from_jwt(token).key
        claims = jwt.decode(
            token,
            key,
            algorithms=[SERVICE_ALG],
            audience=env("SERVICE_AUDIENCE"),
            options={"require": ["exp", "iat", "iss", "aud", "email"], "verify_iss": False},
        )
    except (jwt.InvalidTokenError, jwt.PyJWKClientError):
        raise Unauthorized(_INVALID)
    if claims["iss"] not in GOOGLE_ISSUERS:
        raise Unauthorized(_INVALID)
    if claims.get("email_verified") is not True or claims["email"] not in env_list("ALLOWED_CALLERS"):
        raise Forbidden("Caller is not allowed")
    return claims


def require_service(req) -> Principal:
    claims = verify_service_token(bearer_token(req.headers))
    return Principal("service", claims["email"], claims=claims)


def require_staff_or_service(req, roles=ROLES) -> Principal:
    """Staff with one of `roles`, or an allowed service account."""
    token = bearer_token(req.headers)
    try:
        alg = jwt.get_unverified_header(token).get("alg")
    except jwt.InvalidTokenError:
        raise Unauthorized(_INVALID)
    if alg == SERVICE_ALG:
        claims = verify_service_token(token)
        return Principal("service", claims["email"], claims=claims)
    return _staff_principal(token, roles)
