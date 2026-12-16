import os
import functions_framework
import json
from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter
import jwt
import datetime
import random
import string
import requests
import uuid
from datetime import timedelta

SECRET_KEY = os.environ["SECRET_KEY"]

metadata_url = "http://metadata.google.internal/computeMetadata/v1/instance/zone"


def datetime_to_string(dt):
    return dt.isoformat()

def string_to_datetime(s):
    return datetime.datetime.fromisoformat(s)

def create_jwt(phone_number: str, secret_key: str, expire_minutes: int = 60) -> str:
    """
    Generate a JWT token containing a phone number and a UUID.

    Args:
        phone_number (str): The phone number to include in the token.
        secret_key (str): The secret key to sign the token.
        expire_minutes (int): Token expiration time in minutes. Default is 60 minutes.

    Returns:
        str: The encoded JWT token.
    """
    payload = {
        "phone_number": phone_number,
        "uuid": str(uuid.uuid4()),
        "iat": datetime.utcnow(),  # issued at
        "exp": datetime.utcnow() + timedelta(minutes=expire_minutes)  # expiration
    }

    token = jwt.encode(payload, secret_key, algorithm="HS512")
    return token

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

    headers = {
        "Access-Control-Allow-Origin": "*",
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


                db = firestore.Client(project=os.getenv("GCP_PROJECT"), database=os.getenv("FIRESTORE_DATABASE", "(default)"))
                token = req.headers['Authorization'].split(" ")[1]

                decoded_payload = jwt.decode(token, SECRET_KEY, algorithms=['HS512'])

                phone_number=decoded_payload['phone_number']


                otp_ref = db.collection('otp').document(phone_number)
                otp_doc = otp_ref.get()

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


                expiry_time = datetime.datetime.now() + datetime.timedelta(minutes=OPT_TIMEOUT)


                otp_ref = db.collection('otp').document(phone_number)
                otp_ref.set({
                    'otp': otp,
                    'expiry_time': expiry_time,
                    'request_times': request_times

                })

                data = {
                            "phone_number":str(phone_number),
                            "otp":str(otp)
                        }

                response = requests.post(otp_sender_url,json=data)
                if response.status_code == 200:
                    status_code=200
                    res['message']="OTP sent"


        else:
                res["error"]='Token or data is missing'
                status_code=401


    except jwt.ExpiredSignatureError as e:
        res["error"]="An error occurred"
        status_code=500

    except Exception as ee:
        res["error"]="An error occurred"
        status_code=500

    finally:
        return res,status_code,headers
