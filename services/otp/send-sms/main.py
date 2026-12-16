from flask import jsonify,abort
import functions_framework
import requests
import json
from google.cloud import logging as cloud_logging
import logging
import hashlib
import json
from datetime import datetime
import pytz
import os
import re

client = cloud_logging.Client()
handler = client.get_default_handler()
cloud_logger = logging.getLogger('cloudLogger')
cloud_logger.setLevel(logging.INFO)
cloud_logger.addHandler(handler)
from pydantic import BaseModel, Field, EmailStr, ValidationError
from typing import Optional

class OtpInfo(BaseModel):
    phone_number: Optional[str] = None
    otp: Optional[str] = None


@functions_framework.http
def send_sms_otp(req):
    if req.method!='POST':
            abort(405)

    try:

        username = os.environ["OTP_USER"]
        password = os.environ["OTP_PASSWORD"]

        res={}
        status_code=200
        otpInfo = req.get_json(silent=True)
        OtpInfo.model_validate(otpInfo)
        if otpInfo:
                    timezone = pytz.timezone(os.getenv('TIMEZONE', 'UTC'))
                    now = datetime.now(timezone).strftime('%Y-%m-%dT%H:%M:%S')

                    digest = hashlib.md5(password.encode()).hexdigest()

                    otp_message = f"Your one-time passcode is {otpInfo['otp']}."
                    body = {
                        "messages": [
                            {
                                "number": otpInfo["phone_number"],
                                "mask": os.environ["SMS_SENDER_ID"],
                                "text": otp_message,
                                "campaignName": "OTP"
                            }
                        ]
                    }
                    url = os.environ["SMS_API_URL"]

                    headers = {
                        "Content-Type": "application/json",
                        "USER": username,
                        "DIGEST": digest,
                        "CREATED": now
                    }


                    response = requests.post(url, data=json.dumps(body), headers=headers)

                    if response.status_code == 200:
                        res['message']="OTP sent"
                    else:
                        cloud_logger.error(f"Failed to send OTP: {response.status_code}: {response.text}")
                        res["error"]="An error occurred"
                        status_code=500
        else:

                res["error"]="OTP info not available"
                status_code=500

    except Exception as e:
        cloud_logger.error(e)
        res["error"]="An error occurred"
        status_code=500
    finally:
        return (jsonify(res),status_code)
