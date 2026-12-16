"""Deliver a passcode through the SMS provider. Private: only otp/send may call it."""
import hashlib
import json
from datetime import datetime
from zoneinfo import ZoneInfo

import functions_framework
from pydantic import Field

from common import otp, outbound
from common.auth import require_service
from common.config import env, secret
from common.http import Reply, endpoint, parse_body
from common.models import Strict


class SmsRequest(Strict):
    phone_number: str = Field(pattern=r"^\d{8,15}$")
    otp: str = Field(pattern=r"^\d{4,8}$")


@functions_framework.http
@endpoint("POST")
def send_sms_otp(req):
    require_service(req)
    body = parse_body(req, SmsRequest)
    now = datetime.now(ZoneInfo(env("TIMEZONE", "UTC"))).strftime("%Y-%m-%dT%H:%M:%S")
    # The provider's API authenticates with an MD5 digest of the password; it is not used to store anything.
    digest = hashlib.md5(secret("OTP_PASSWORD", min_length=1).encode(), usedforsecurity=False).hexdigest()
    message = {
        "messages": [{
            "number": body.phone_number,
            "mask": env("SMS_SENDER_ID"),
            "text": f"Your one-time passcode is {body.otp}. It expires in {otp.TTL_SECONDS // 60} minutes.",
            "campaignName": "OTP",
        }]
    }
    headers = {"Content-Type": "application/json", "USER": env("OTP_USER"), "DIGEST": digest, "CREATED": now}
    response = outbound.post(env("SMS_API_URL"), data=json.dumps(message), headers=headers)
    outbound.ensure_ok(response, "sms-provider")
    return Reply(message="OTP sent")
