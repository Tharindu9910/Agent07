"""Calls to other services and to third-party APIs, always with a timeout.

call_service signs a short-lived token with this service's own key; the receiver
checks it with auth.require_service. No secret is shared between services.
"""
from urllib.parse import urlsplit

import requests

from . import service_tokens
from .errors import UpstreamError
from .logs import get_logger

log = get_logger("outbound")
DEFAULT_TIMEOUT = 10


def audience_for(url: str) -> str:
    """The token audience for a URL: its scheme and host (the receiver's SERVICE_AUDIENCE)."""
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}"


def post(url: str, *, json=None, data=None, headers=None, timeout: float = DEFAULT_TIMEOUT) -> requests.Response:
    try:
        return requests.post(url, json=json, data=data, headers=headers, timeout=timeout)
    except requests.RequestException as err:
        log.error("Request to %s failed: %s", audience_for(url), type(err).__name__)
        raise UpstreamError() from err


def call_service(url: str, payload: dict, *, timeout: float = DEFAULT_TIMEOUT) -> requests.Response:
    headers = {"Authorization": f"Bearer {service_tokens.mint(audience_for(url))}"}
    return post(url, json=payload, headers=headers, timeout=timeout)


def ensure_ok(response: requests.Response, name: str) -> requests.Response:
    """Raise UpstreamError unless the response is 2xx. Logs the status only, never the body."""
    if not response.ok:
        log.error("%s returned HTTP %s", name, response.status_code)
        raise UpstreamError()
    return response


def ok_json(response: requests.Response, name: str) -> dict:
    """The JSON body of a 2xx response; otherwise raise UpstreamError."""
    ensure_ok(response, name)
    try:
        body = response.json()
    except ValueError:
        log.error("%s returned a non-JSON body", name)
        raise UpstreamError()
    return body if isinstance(body, dict) else {}
