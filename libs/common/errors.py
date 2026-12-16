"""Exceptions that map to HTTP responses. Their messages are safe to show to callers."""


class HttpError(Exception):
    status = 500
    default_message = "Internal Server Error"

    def __init__(self, message: str | None = None, headers: dict | None = None):
        self.message = message or self.default_message
        self.headers = headers or {}
        super().__init__(self.message)


class BadRequest(HttpError):
    status = 400
    default_message = "Bad request"


class Unauthorized(HttpError):
    status = 401
    default_message = "Unauthorized"


class Forbidden(HttpError):
    status = 403
    default_message = "Forbidden"


class NotFound(HttpError):
    status = 404
    default_message = "Not found"


class Conflict(HttpError):
    status = 409
    default_message = "Already exists"


class PayloadTooLarge(HttpError):
    status = 413
    default_message = "Request body too large"


class TooManyRequests(HttpError):
    status = 429
    default_message = "Too many requests. Try again later."

    def __init__(self, retry_after: int, message: str | None = None):
        super().__init__(message, {"Retry-After": str(max(int(retry_after), 1))})


class UpstreamError(HttpError):
    status = 502
    default_message = "A dependent service failed. Try again later."


class ServiceUnavailable(HttpError):
    status = 503
    default_message = "This feature is not available right now."
