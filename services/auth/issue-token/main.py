"""Start a widget chat session: a server-chosen session ID inside a short-lived token."""
import uuid

import functions_framework

from common import auth, ratelimit
from common.config import env_list
from common.errors import Forbidden
from common.http import Reply, client_ip, endpoint


@functions_framework.http
@endpoint("POST")
def issue_widget_token(req):
    origin = req.headers.get("Origin")
    if origin not in env_list("ALLOWED_ORIGINS"):
        raise Forbidden("Origin not allowed")
    ratelimit.hit("issue-token:ip", client_ip(req), limit=30, window=3600)
    return Reply(data=auth.issue_widget_token(str(uuid.uuid4()), origin), message="Successful")
