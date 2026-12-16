from flask import Flask, jsonify,abort
import functions_framework
import json
from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter
from google.cloud import logging as cloud_logging
import logging
import os
import datetime
from datetime import timedelta, timezone

OTP_LEN=6
MAX_RETRY_TIMES=3 #times
NEXT_TRY=1 #min
OPT_TIMEOUT=2 #min

SECRET_KEY = os.environ["SECRET_KEY"]

client = cloud_logging.Client()
handler = client.get_default_handler()
cloud_logger = logging.getLogger('cloudLogger')
cloud_logger.setLevel(logging.INFO)
cloud_logger.addHandler(handler)
metadata_url = "http://metadata.google.internal/computeMetadata/v1/instance/zone"


def datetime_to_string(dt):
    return dt.isoformat()

def string_to_datetime(s):
    return datetime.datetime.fromisoformat(s)


@functions_framework.http
def validate_otp(req):
    if req.method == "OPTIONS":
        headers = {
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Allow-Methods": "GET",
            "Access-Control-Allow-Headers": "Authorization,Content-Type",
            "Access-Control-Max-Age": "3600",
        }

        return ("", 204, headers)

    headers = {"Access-Control-Allow-Origin": "*",
                "Access-Control-Allow-Headers": "Authorization, Content-Type"
            }
    try:
        res={}
        status_code=200
        validate_times=[]

        if req.method!='POST':
            res["error"]='Method Not Allowed'
            status_code=405
            return res,status_code,headers

        request_json = req.get_json(silent=True)
        if 'Authorization' in req.headers :
            otp_entered=request_json.get('otp')
            phone_number=request_json.get('phone_number')

            if not phone_number or not otp_entered:
                res["error"]='Required data is missing'
                status_code=400
                return res,status_code,headers
            db = firestore.Client(project=os.getenv("GCP_PROJECT"), database=os.getenv("FIRESTORE_DATABASE", "(default)"))
            otp_doc = db.collection('otps').document(phone_number).get()
            if not otp_doc.exists:
                return jsonify({'error': 'OTP not found or expired'}), 400,headers


            otp_data = otp_doc.to_dict()
            stored_otp = otp_data.get('otp')

            expiry_time = otp_data.get('expiry_time')


            if otp_doc.exists:
                validate_times = otp_data.get('validate_times', [])
                validate_times = [string_to_datetime(t) for t in validate_times]

                current_time = datetime.datetime.now(timezone.utc)
                validate_times = [t for t in validate_times if current_time - t < datetime.timedelta(minutes=NEXT_TRY)]

                if len(validate_times) >= MAX_RETRY_TIMES:
                    next_retry_time = min(validate_times) + datetime.timedelta(minutes=NEXT_TRY)
                    time_diff = next_retry_time - current_time
                    minutes, seconds = divmod(time_diff.total_seconds(), 60)

                    res["next_retry_time"]=f"{int(minutes)} minutes and {int(seconds)} seconds"
                    res["error"]="Exceeded validate request limit.."

                    status_code=429
                    return res,status_code,headers

                validate_times = [datetime_to_string(t) for t in validate_times]
                validate_times.append(datetime_to_string(current_time))

                otp_ref = db.collection('otps').document(phone_number)
                otp_ref.update({
                    'validate_times': validate_times
                })


                if datetime.datetime.now(timezone.utc) > expiry_time:
                    return jsonify({'error': 'OTP expired..pls request new OTP...'}), 408,headers

                if otp_entered != stored_otp:
                    return jsonify({'error': 'Invalid OTP'}), 400,headers

                else:


                    return jsonify({'message':"Successfull", 'data': "OTP Validated" }), 200,headers


            else:
                    res["error"]="OTP not available!"
                    status_code=400
                    return res,status_code,headers


        else:
                res["error"]="Token is missing!"
                status_code=401
                return res,status_code,headers


    except Exception as ee:
        cloud_logger.error(f"error: {ee}")
        res["error"]="An error occurred"
        status_code=500
        return res,status_code,headers
