"""Tool functions the support agent will call: cards, customer records and OTP."""
import logging
import os
from datetime import datetime, timedelta, timezone

import requests
from google.cloud import firestore
from google.cloud import logging as cloud_logging
from requests.exceptions import RequestException

client = cloud_logging.Client()
handler = client.get_default_handler()
cloud_logger = logging.getLogger('cloudLogger')
cloud_logger.setLevel(logging.INFO)
cloud_logger.addHandler(handler)


class DataNotFound(Exception):
    """Raised when the requested data not found"""


class ExternalAPIError(Exception):
    """Raised when External api error occurs"""


def service_auth_header():
    return f"Bearer {os.environ['SERVICE_TOKEN']}"


def read_card_status(card_id):
    try:
        db = firestore.Client(project=os.getenv("GCP_PROJECT"), database=os.getenv("FIRESTORE_DATABASE", "(default)"))
        customer_ref = db.collection('customers')

        query = customer_ref.where("card_number", "==", card_id).limit(1)
        docs = list(query.stream())  # convert generator to list

        if not docs:
            raise DataNotFound("Card Data Not Found")

        customer_data = docs[0].to_dict()
        card_status = customer_data.get("status")
        return {"sucess":True,"status":card_status, "message":"Card status retrieved successfully"}


    except DataNotFound as e:
        cloud_logger.error(f"Data Not Found: {e}")
        return {"sucess":False,"status":None, "message":e}

    except Exception as e:
        cloud_logger.error(f"Error reading card status: {e}")
        return {"sucess":False,"status":None, "message":e}


def change_card_status(card_id,status):
    try:
        db = firestore.Client(project=os.getenv("GCP_PROJECT"), database=os.getenv("FIRESTORE_DATABASE", "(default)"))
        current_time = datetime.now(timezone.utc)
        customer_ref = db.collection('customers')

        query = customer_ref.where("card_number", "==", card_id).limit(1)
        docs = list(query.stream())

        if not docs:
            raise DataNotFound("Card Data Not Found")

        doc_ref = docs[0].reference
        doc_ref.update({"status": status, "updated_at": current_time  })
        return {"sucess":True, "message":"Card status updated successfully"}


    except DataNotFound as e:
        cloud_logger.error(f"Data Not Found: {e}")
        return {"sucess":False,"message":e}

    except Exception as e:
        cloud_logger.error(f"Error reading card status: {e}")
        return {"sucess":False,"message":e}

def update_customer_data(card_number:str,update_data:dict,forward_headers:dict):

    UPDATE_DATA = os.environ["CUSTOMER_UPDATE_URL"]
    try:
        response = requests.post(UPDATE_DATA,params={"card_id": card_number},json=update_data, headers=forward_headers)
        if response.status_code != 200:
            error_msg = (
                f"Failed to update data: {response.status_code}: {response.text}"
            )
            cloud_logger.error(error_msg)
            raise ExternalAPIError("Failed to update data. Please try agin later")
        return {"sucess":True,"data":response.json().get("data"),"message":"Successfully updated the data"}

    except ExternalAPIError as e:
        error_msg = f"Request exception occurred: {e}"
        cloud_logger.error(error_msg)
        return {"sucess":False,"data":{},"message":"Failed to update data. Please try agin later"}
    except RequestException as e:
        error_msg = f"Request exception occurred: {e}"
        cloud_logger.error(error_msg)
        return {"sucess":False,"data":{},"message":"Failed to update data. Please try agin later"}
    except Exception as e:
        cloud_logger.error(f"Unexpected error: {e}")
        return {"sucess":False,"data":{},"message":"Failed to update data. Please try agin later"}

def read_customer_data(nic:str,fields:list):
    headers = {
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Allow-Headers": "Authorization, Content-Type",
        'Authorization': service_auth_header(),
        'Content-Type': 'application/json'
    }
    data_obj = {
        "fields":fields,
        "nic": nic
    }
    READ_DATA = os.environ["CUSTOMER_READ_URL"]
    try:
        response = requests.post(READ_DATA,json=data_obj, headers=headers)
        if response.status_code != 200:
            error_msg = (
                f"Failed to Read data: {response.status_code}: {response.text}"
            )
            cloud_logger.error(error_msg)
            raise ExternalAPIError("Failed to read data. Please try agin later")
        return {"sucess":True,"data":response.json().get("data"),"message":"Successfully read the data"}

    except ExternalAPIError as e:
        error_msg = f"Request exception occurred: {e}"
        cloud_logger.error(error_msg)
        return {"sucess":False,"data":{},"message":"Failed to read data. Please try agin later"}
    except RequestException as e:
        error_msg = f"Request exception occurred: {e}"
        cloud_logger.error(error_msg)
        return {"sucess":False,"data":{},"message":"Failed to read data. Please try agin later"}
    except Exception as e:
        cloud_logger.error(f"Unexpected error: {e}")
        return {"sucess":False,"data":{},"message":"Failed to read data. Please try agin later"}

def send_otp(phone_number:str):
    headers = {
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Allow-Headers": "Authorization, Content-Type",
        'Authorization': service_auth_header(),
        'Content-Type': 'application/json'
    }
    SEND_OPT = os.environ["OTP_SEND_URL"]
    current_time = datetime.now(timezone.utc)
    expiry_time = current_time + timedelta(minutes=5)
    masked = f"+{phone_number[:5]}****{phone_number[-3:]}"
    data_obj = {
        "phone_number": phone_number
    }
    try:
        response = requests.post(SEND_OPT,json=data_obj, headers=headers)
        if response.status_code != 200:
            if response.status_code == 400:
                raise ExternalAPIError(response.text)
            error_msg = (
                f"Failed to send OTP: {response.status_code}: {response.text}"
            )
            cloud_logger.error(error_msg)
            raise ExternalAPIError("Failed to send OTP. Please try agin later")
        data = {
            "otp_sent_at": current_time.isoformat(),
            "expires_in": expiry_time.isoformat(),
            "masked_phone": masked
        }
        return {"sucess":True,"data":data,"message":"OTP sent successfully"}

    except ExternalAPIError as e:
        error_msg = f"Request exception occurred: {e}"
        cloud_logger.error(error_msg)
        return {"sucess":False,"message":{e}}
    except RequestException as e:
        error_msg = f"Request exception occurred: {e}"
        cloud_logger.error(error_msg)
        return {"sucess":False,"message":"Failed to send OTP. Please try agin later"}
    except Exception as e:
        cloud_logger.error(f"Unexpected error: {e}")
        return {"sucess":False,"message":"Unexpected error:Failed to send OTP. Please try agin later"}

def verify_otp(phone_number:str,otp:str):
    headers = {
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Allow-Headers": "Authorization, Content-Type",
        'Authorization': service_auth_header(),
        'Content-Type': 'application/json'
    }
    VERIFY_OPT = os.environ["OTP_VALIDATE_URL"]
    current_time = datetime.now(timezone.utc)
    data_obj = {
        "phone_number": phone_number,
        "otp":otp
    }
    try:
        response = requests.post(VERIFY_OPT,json=data_obj, headers=headers)
        if response.status_code != 200:
            if response.status_code == 408:
                raise ExternalAPIError("OTP has expired. Please request a new one.")
            if response.status_code == 400:
                raise ExternalAPIError("Invalid OTP. Please check and try again.")
            error_msg = (
                f"Failed to verify OTP: {response.status_code}: {response.text}"
            )
            cloud_logger.error(error_msg)
            raise ExternalAPIError("Failed to verify OTP. Please try again later")
        return {"sucess":True,"data":{"verified_at": current_time.isoformat()},"message":"OTP verified successfully"}

    except ExternalAPIError as e:
        error_msg = f"Request exception occurred: {e}"
        cloud_logger.error(error_msg)
        return {"sucess":False,"message":{e}}
    except RequestException as e:
        error_msg = f"Request exception occurred: {e}"
        cloud_logger.error(error_msg)
        return {"sucess":False,"message":"Failed to verify OTP. Please try again later"}
    except Exception as e:
        cloud_logger.error(f"Unexpected error: {e}")
        return {"sucess":False,"message":"Unexpected error:Failed to verify OTP. Please try again later"}
