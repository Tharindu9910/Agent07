import os
import functions_framework
import json
from datetime import datetime
from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter
import jwt
import datetime
import random
import string
import requests
from google.cloud import logging as cloud_logging
import logging
import re

OTP_LEN=6
MAX_RETRY_TIMES=3 #times
NEXT_TRY=1 #min
OPT_TIMEOUT=2 #min

client = cloud_logging.Client()
handler = client.get_default_handler()
cloud_logger = logging.getLogger('cloudLogger')
cloud_logger.setLevel(logging.INFO)
cloud_logger.addHandler(handler)
metadata_url = "http://metadata.google.internal/computeMetadata/v1/instance/zone"
SECRET_KEY = os.environ["SECRET_KEY"]

class BadRequest(Exception): pass

def datetime_to_string(dt):
    return dt.isoformat()

def string_to_datetime(s):
    return datetime.datetime.fromisoformat(s)

def format_phone_number(phone: str) -> dict:
    if not phone or not isinstance(phone, str):
        return {"valid": False, "formatted": None, "error": "Phone must be a non-empty string"}

    phone = re.sub(r"\D", "", phone)

    if phone.startswith("0"):
        phone = "94" + phone[1:]
    elif phone.startswith("94"):
        pass  # already correct
    elif len(phone) == 9:
        phone = "94" + phone
    else:
        return {"valid": False, "formatted": None, "error": "Invalid format or country code"}

    if not re.match(r"^94\d{9}$", phone):
        return {"valid": False, "formatted": None, "error": "Invalid phone number length"}

    valid_prefixes = [
        "94" + p for p in [
            "71", "72", "75", "76", "77", "78",  # Mobile prefixes
            "11", "21", "23", "24", "25", "26", "27", "31", "32", "33", "34", "35", "36", "37", "38", "41", "45", "47", "51", "52", "54", "55", "57", "63", "65", "66", "67", "81", "91"  # Landline
        ]
    ]
    if not any(phone.startswith(p) for p in valid_prefixes):
        return {"valid": False, "formatted": None, "error": "Unknown prefix"}

    return {"valid": True, "formatted": phone, "error": None}

@functions_framework.http
def send_otp(req):

    if req.method == "OPTIONS":
        headers = {
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Allow-Methods": "POST",
            "Access-Control-Allow-Headers": "Authorization,Content-Type",
            "Access-Control-Max-Age": "3600",
        }

        return ("", 204, headers)

    headers = {"Access-Control-Allow-Origin": "*",
                "Access-Control-Allow-Headers": "Authorization, Content-Type"
            }

    otp_sender_url = os.environ["SMS_SENDER_URL"]

    try:
        res={}
        status_code=200

        if req.method!='POST':

            res["error"]='Method Not Allowed'
            status_code=405
            return res,status_code,headers


        request_json = req.get_json(silent=True)

        if 'Authorization' in req.headers:
                cloud_logger.error(f"1")
                db = firestore.Client(project=os.getenv("GCP_PROJECT"), database=os.getenv("FIRESTORE_DATABASE", "(default)"))
                phone_number=request_json.get('phone_number')
                if not phone_number:
                    res["error"]='Phone Number is missing'
                    status_code=400
                    return res,status_code,headers
                format = format_phone_number(phone_number)

                if format['valid'] is False:
                    raise BadRequest(f"{format.get('error', 'Invalid phone number')}. Please check and try again.")

                otp_ref = db.collection('otps').document(format['formatted'])
                otp_doc = otp_ref.get()
                cloud_logger.error(f"2")
                if otp_doc.exists:
                    otp_data = otp_doc.to_dict()
                    request_times = otp_data.get('request_times', [])

                    request_times = [string_to_datetime(t) for t in request_times]

                    current_time = datetime.datetime.now()
                    request_times = [t for t in request_times if current_time - t < datetime.timedelta(minutes=NEXT_TRY)]

                    if len(request_times) >= MAX_RETRY_TIMES:
                        next_retry_time = min(request_times) + datetime.timedelta(minutes=NEXT_TRY)
                        time_diff = next_retry_time - current_time
                        minutes, seconds = divmod(time_diff.total_seconds(), 60)

                        res["error"]='Exceeded OTP request limit. Try again later.'
                        res["next_retry_time"]=f"{int(minutes)} minutes and {int(seconds)} seconds"
                        status_code=429
                        return res,status_code,headers


                    request_times = [datetime_to_string(t) for t in request_times]
                    request_times.append(datetime_to_string(current_time))
                else:
                    request_times = [datetime_to_string(datetime.datetime.now())]

                otp = ''.join(random.choices(string.digits, k=OTP_LEN))

                cloud_logger.error(f"3")
                expiry_time = datetime.datetime.now() + datetime.timedelta(minutes=OPT_TIMEOUT)


                otp_ref.set({
                    'otp': otp,
                    'expiry_time': expiry_time,
                    'request_times': request_times

                })

                data = {
                            "phone_number":str(format['formatted']),
                            "otp":str(otp)
                        }
                try:
                    response = requests.post(otp_sender_url,json=data)
                    if response.status_code == 200:
                        status_code=200
                        res['message']="OTP sent"
                    else:
                        cloud_logger.error(f"Failed to send OTP: {response.status_code}: {response.text}")
                        status_code=500
                        res["error"]="Failed to send OTP. Please try again later."
                except Exception as e:
                    cloud_logger.error(f"error while sending otp: {e}")
                    status_code=500
                    res["error"]="Failed to send OTP. Please try again later."

        else:
            res["error"]='Token or data is missing'
            status_code=401

    except BadRequest as e:
        cloud_logger.error(e)
        res["error"]=str(e)
        status_code=400


    except Exception as ee:
        cloud_logger.error(f"error: {ee}")
        res["error"]="An error occurred while sending otp"
        status_code=500

    finally:
        cloud_logger.error(f"finaly")
        return res,status_code,headers
