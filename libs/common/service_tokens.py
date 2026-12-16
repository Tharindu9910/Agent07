"""Tokens one service uses to call another, signed with the caller's own Ed25519 key.

The caller holds its private key and receivers hold only public keys, so nothing a
receiver stores can mint a token, and one service cannot sign as another.

A service that calls others needs:
    SERVICE_NAME, SERVICE_KEY_ID, SERVICE_SIGNING_KEY (private key, PEM)
A service that is called needs:
    SERVICE_AUDIENCE (its own base URL), ALLOWED_CALLERS (service names) and
    SERVICE_PUBLIC_KEYS, a JWKS in which each key also names its owner in "svc".

scripts/service_keys.py makes the keys.
"""
import json
import time
import uuid
from functools import lru_cache

import jwt
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import load_pem_private_key
from jwt.utils import base64url_decode

from .config import ConfigError, env, env_list
from .errors import Forbidden, Unauthorized

ALGORITHM = "EdDSA"
LIFETIME = 60        # seconds a minted token lasts
MAX_LIFETIME = 300   # a receiver refuses anything longer, however it was signed
LEEWAY = 5           # clock difference tolerated between hosts
REUSE_MARGIN = 10    # a cached token is replaced this long before it expires

_minted: dict[tuple, tuple[str, int]] = {}


# ---- calling ----

@lru_cache(maxsize=1)
def _private_key(pem: str) -> Ed25519PrivateKey:
    try:
        # Accepts the key on one line with \n escapes, which .env files need.
        key = load_pem_private_key(pem.replace("\\n", "\n").encode(), password=None)
    except (ValueError, TypeError):
        raise ConfigError("SERVICE_SIGNING_KEY is not an unencrypted PEM private key")
    if not isinstance(key, Ed25519PrivateKey):
        raise ConfigError("SERVICE_SIGNING_KEY must be an Ed25519 key")
    return key


def mint(audience: str) -> str:
    """This service's token for the receiver at `audience`, reused until it is nearly expired."""
    name, kid, pem = env("SERVICE_NAME"), env("SERVICE_KEY_ID"), env("SERVICE_SIGNING_KEY")
    now = int(time.time())
    cached = _minted.get((name, kid, pem, audience))
    if cached and cached[1] - now > REUSE_MARGIN:
        return cached[0]
    claims = {"iss": name, "sub": name, "aud": audience, "typ": "service",
              "iat": now, "exp": now + LIFETIME, "jti": uuid.uuid4().hex}
    token = jwt.encode(claims, _private_key(pem), algorithm=ALGORITHM, headers={"kid": kid})
    _minted[(name, kid, pem, audience)] = (token, claims["exp"])
    return token


# ---- being called ----

@lru_cache(maxsize=1)
def _public_keys(jwks: str) -> dict[str, tuple[str, Ed25519PublicKey]]:
    """{kid: (owner, key)}. A malformed list is a configuration error, never a shorter list."""
    registry = {}
    try:
        for entry in json.loads(jwks)["keys"]:
            if "d" in entry:
                raise ConfigError("SERVICE_PUBLIC_KEYS contains a private key")
            if entry["kty"] != "OKP" or entry["crv"] != "Ed25519" or entry["kid"] in registry:
                raise ValueError
            key = Ed25519PublicKey.from_public_bytes(base64url_decode(entry["x"]))
            registry[entry["kid"]] = (entry["svc"], key)
    except (ValueError, KeyError, TypeError):
        raise ConfigError("SERVICE_PUBLIC_KEYS must be a JWKS of Ed25519 keys, each with a unique kid and an svc")
    return registry


def verify(token: str) -> dict:
    """The claims of a token minted for this service by an allowed caller."""
    audience = env("SERVICE_AUDIENCE")
    keys = _public_keys(env("SERVICE_PUBLIC_KEYS"))
    try:
        owner, key = keys[jwt.get_unverified_header(token)["kid"]]
        claims = jwt.decode(
            token,
            key,
            algorithms=[ALGORITHM],
            audience=audience,
            leeway=LEEWAY,
            options={"require": ["exp", "iat", "iss", "sub", "aud", "typ", "jti"]},
        )
        lifetime = int(claims["exp"]) - int(claims["iat"])
    except (jwt.InvalidTokenError, KeyError, TypeError, ValueError):
        raise Unauthorized("Invalid or expired token")
    if claims["typ"] != "service" or claims["iss"] != owner or claims["sub"] != owner or lifetime > MAX_LIFETIME:
        raise Unauthorized("Invalid or expired token")
    if owner not in env_list("ALLOWED_CALLERS"):
        raise Forbidden("Caller is not allowed")
    return claims
