"""Swap a widget token that is valid, or expired by at most REFRESH_GRACE seconds, for a fresh one."""
import functions_framework

from common import auth, ratelimit
from common.config import env_list
from common.errors import Forbidden
from common.http import Reply, endpoint

REFRESH_GRACE = 600


@functions_framework.http
@endpoint("POST")
def refresh_widget_token(req):
    origin = req.headers.get("Origin")
    if origin not in env_list("ALLOWED_ORIGINS"):
        raise Forbidden("Origin not allowed")
    claims = auth.verify_widget_token(auth.bearer_token(req.headers), origin, leeway=REFRESH_GRACE)
    ratelimit.hit("refresh-token:session", claims["sub"], limit=20, window=3600)
    token = auth.issue_widget_token(claims["sub"], origin, claims["session_expires_at"])
    return Reply(data=token, message="Successful")
