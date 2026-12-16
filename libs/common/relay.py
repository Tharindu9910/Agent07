"""Pass a downstream service's client errors (400/429) through; anything else becomes 502."""
from .errors import BadRequest, TooManyRequests
from .outbound import ok_json


def relay_errors(response, name: str) -> dict:
    if response.status_code == 400:
        raise BadRequest(_error_text(response))
    if response.status_code == 429:
        raise TooManyRequests(int(response.headers.get("Retry-After", "60")), _error_text(response))
    return ok_json(response, name)


def _error_text(response) -> str | None:
    try:
        body = response.json()
    except ValueError:
        return None
    error = body.get("error") if isinstance(body, dict) else None
    return error if isinstance(error, str) else None
