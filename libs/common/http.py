"""HTTP plumbing for the Cloud Functions: CORS from an allowlist, JSON replies, safe errors."""
import functools
import os
from dataclasses import dataclass

from flask import Response, jsonify, make_response
from pydantic import BaseModel, ValidationError

from .config import env_list
from .errors import BadRequest, HttpError, PayloadTooLarge
from .logs import get_logger

log = get_logger("http")

MAX_BODY_BYTES = 64 * 1024
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
}


@dataclass
class Reply:
    data: object = None
    message: str = "OK"
    status: int = 200


def cors_headers(origin: str | None, methods: tuple[str, ...]) -> dict:
    """CORS headers only for origins listed in ALLOWED_ORIGINS. Never "*"."""
    if not origin or origin not in env_list("ALLOWED_ORIGINS"):
        return {}
    return {
        "Access-Control-Allow-Origin": origin,
        "Access-Control-Allow-Methods": ", ".join((*methods, "OPTIONS")),
        "Access-Control-Allow-Headers": "Authorization, Content-Type",
        "Access-Control-Max-Age": "3600",
        "Vary": "Origin",
    }


def json_response(status: int, *, message=None, error=None, data=None, headers=None) -> Response:
    body = {"success": status < 400}
    if message is not None:
        body["message"] = message
    if error is not None:
        body["error"] = error
    if data is not None:
        body["data"] = data
    response = make_response(jsonify(body), status)
    response.headers.update(SECURITY_HEADERS)
    response.headers.update(headers or {})
    return response


def endpoint(*methods: str):
    """Wrap a handler with preflight, method check, CORS and error mapping.

    The handler returns a Reply, plain data, or a ready Flask Response. Raising an
    HttpError gives that status; anything else is logged and becomes a bare 500,
    so internal details never reach the caller.
    """
    methods = methods or ("POST",)

    def decorate(handler):
        @functools.wraps(handler)
        def wrapper(req):
            cors = cors_headers(req.headers.get("Origin"), methods)
            if req.method == "OPTIONS":
                return ("", 204, cors)
            if req.method not in methods:
                return json_response(405, error="Method Not Allowed", headers=cors)
            try:
                result = handler(req)
            except HttpError as err:
                return json_response(err.status, error=err.message, headers={**cors, **err.headers})
            except Exception:
                log.exception("Unhandled error in %s", handler.__name__)
                return json_response(500, error="Internal Server Error", headers=cors)
            if isinstance(result, Response):
                result.headers.update(SECURITY_HEADERS)
                result.headers.update(cors)
                return result
            if not isinstance(result, Reply):
                result = Reply(data=result)
            return json_response(result.status, message=result.message, data=result.data, headers=cors)

        return wrapper

    return decorate


def parse_body(req, model: type[BaseModel], allow_empty: bool = False):
    """Validate the JSON body against a pydantic model. Unknown fields are refused by the models."""
    if (req.content_length or 0) > MAX_BODY_BYTES:
        raise PayloadTooLarge()
    payload = req.get_json(silent=True)
    if payload is None and allow_empty:
        payload = {}
    if not isinstance(payload, dict):
        raise BadRequest("Expected a JSON object")
    return validate(model, payload)


def validate(model: type[BaseModel], payload: dict):
    try:
        return model.model_validate(payload)
    except ValidationError as err:
        fields = sorted({".".join(str(part) for part in e["loc"]) or "body" for e in err.errors()})
        raise BadRequest(f"Invalid or missing fields: {', '.join(fields)}")


def client_ip(req) -> str:
    """The caller's IP as seen by the reverse proxy in front.

    That proxy appends the real client address to X-Forwarded-For, so the
    rightmost entry is trusted and earlier ones (which the client controls) are
    ignored. TRUSTED_PROXY_HOPS counts further proxies, such as a load balancer.
    With no proxy at all the header is whatever the client sends, so never expose
    a function directly.
    """
    hops = int(os.environ.get("TRUSTED_PROXY_HOPS", "0"))
    forwarded = [part.strip() for part in req.headers.get("X-Forwarded-For", "").split(",") if part.strip()]
    if len(forwarded) > hops:
        return forwarded[-1 - hops]
    return req.remote_addr or "unknown"
