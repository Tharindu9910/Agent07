"""Who is calling: a widget session, a staff member or another service.

Three token types, kept apart so one can never stand in for another:

- widget:  HS256, signed with JWT_SECRET, aud "widget", bound to the page origin.
- staff:   HS512, signed with STAFF_JWT_SECRET, aud "staff", carries a role.
- service: EdDSA, signed with the calling service's own key (service_tokens), aud is
           this service's URL, and the caller is listed in ALLOWED_CALLERS.

Each check pins its algorithm, audience, issuer and "typ" claim.
"""
import time
import uuid
from dataclasses import dataclass, field
from typing import Mapping

import jwt

from . import service_tokens
from .config import env, secret
from .errors import Forbidden, Unauthorized

WIDGET_ALG = "HS256"
STAFF_ALG = "HS512"
WIDGET_AUDIENCE = "widget"
STAFF_AUDIENCE = "staff"
WIDGET_TOKEN_TTL = 600
WIDGET_SESSION_TTL = 24 * 60 * 60
STAFF_TOKEN_TTL = 30 * 60
ROLES = ("agent", "admin")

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


# ---- services ----

def verify_service_token(token: str) -> dict:
    """Accept a token minted for this service by an allowed service."""
    return service_tokens.verify(token)


def require_service(req) -> Principal:
    claims = verify_service_token(bearer_token(req.headers))
    return Principal("service", claims["sub"], claims=claims)


def require_staff_or_service(req, roles=ROLES) -> Principal:
    """Staff with one of `roles`, or an allowed service."""
    token = bearer_token(req.headers)
    try:
        alg = jwt.get_unverified_header(token).get("alg")
    except jwt.InvalidTokenError:
        raise Unauthorized(_INVALID)
    # Only picks which check to run; each check then pins its own algorithm.
    if alg == service_tokens.ALGORITHM:
        claims = verify_service_token(token)
        return Principal("service", claims["sub"], claims=claims)
    return _staff_principal(token, roles)
