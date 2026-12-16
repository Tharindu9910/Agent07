import os
import functions_framework
from flask import request, jsonify, abort
import firebase_admin
import requests
from requests.exceptions import RequestException,ConnectionError
import logging
from google.cloud import logging as cloud_logging
from google.api_core.exceptions import GoogleAPICallError, PermissionDenied, InvalidArgument
import uuid
from firebase_admin import firestore

client = cloud_logging.Client()
handler = client.get_default_handler()
cloud_logger = logging.getLogger('cloudLogger')
cloud_logger.setLevel(logging.INFO)
cloud_logger.addHandler(handler)

if not firebase_admin._apps:
    firebase_admin.initialize_app()

metadata_url = "http://metadata.google.internal/computeMetadata/v1/instance/zone"

SEND_MSG_URL = f"https://graph.facebook.com/v22.0/{os.environ['WHATSAPP_PHONE_NUMBER_ID']}/messages"
TYPING_INDICATOR_URL = f"https://graph.facebook.com/v22.0/{os.environ['WHATSAPP_PHONE_NUMBER_ID']}/messages"
VERIFY_KEY = os.environ["WHATSAPP_VERIFY_TOKEN"]
ACCESS_TKN = os.environ["WHATSAPP_ACCESS_TOKEN"]
AGENT_URL = os.environ["AGENT_URL"]
BUSINESS_NUMBER = os.environ["WHATSAPP_BUSINESS_NUMBER"]

class InvalidToken(Exception): pass
class BadRequest(Exception): pass
class UnauthorizedAccess(Exception):
    """Raised when unauthorized user request."""
    pass
class BadRequestError(Exception):
    """Raised when the request is invalid or missing required data."""
    pass
class DataNotFound(Exception):
    """Raised when the requested data not found"""
    pass
class ExternalAPIError(Exception):
    """Raised when External api error occurs"""
    pass


def send_reply(receiver_number, reply_message):
    forward_headers = {
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Allow-Headers": "Authorization, Content-Type",
            'Authorization': f'Bearer {ACCESS_TKN}',
            'Content-Type': 'application/json'
        }
    req_body = {
        "messaging_product": "whatsapp",
        "to": receiver_number,
        "type": "text",
        "text": {
            "body": reply_message
        }
    }
    try:
        pass
        response = requests.post(SEND_MSG_URL, json=req_body, headers=forward_headers)
        if response.status_code != 200:
            error_msg = (
                f"Message Sending Failed {response.status_code}: {response.text}"
            )
            cloud_logger.error(error_msg)
            raise ExternalAPIError(error_msg)
        else:
            pass

    except ConnectionError as e:
        error_msg = f"Connection error while sending notification: {e}"
        cloud_logger.error(error_msg)
        raise ExternalAPIError(error_msg)
    except RequestException as e:
        error_msg = f"Request exception occurred: {e}"
        cloud_logger.error(error_msg)
        raise ExternalAPIError(error_msg)
    except DataNotFound as e:
        cloud_logger.error(f"Data Not Found: {e}")
        raise
    except Exception as e:
        cloud_logger.error(f"Unexpected error: {e}")
        raise ExternalAPIError(e)

def show_typing_indicator(message_id):
    forward_headers = {
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Allow-Headers": "Authorization, Content-Type",
            'Authorization': f'Bearer {ACCESS_TKN}',
            'Content-Type': 'application/json'
        }
    req_body = {
        "messaging_product": "whatsapp",
        "status": "read",
        "message_id": message_id,
        "typing_indicator": {
            "type": "text"
        }
    }
    try:
        pass
        response = requests.post(TYPING_INDICATOR_URL, json=req_body, headers=forward_headers)
        if response.status_code != 200:
            error_msg = (
                f"Typing Indecator Failed: {response.status_code}: {response.text}"
            )
            cloud_logger.error(error_msg)
            raise ExternalAPIError(error_msg)

    except ConnectionError as e:
        error_msg = f"Connection error while sending notification: {e}"
        cloud_logger.error(error_msg)
        raise ExternalAPIError(error_msg)
    except RequestException as e:
        error_msg = f"Request exception occurred: {e}"
        cloud_logger.error(error_msg)
        raise ExternalAPIError(error_msg)
    except DataNotFound as e:
        cloud_logger.error(f"Data Not Found: {e}")
        raise
    except Exception as e:
        cloud_logger.error(f"Unexpected error: {e}")
        raise ExternalAPIError(e)

def pass_message_to_agent(message,session_id):
    msg_data = {
            "conversation_id":session_id,
            "message": message
        }
    headers = {
        'Content-Type': 'application/json',
    }
    try:
        msg_response = requests.post(AGENT_URL,json=msg_data,headers=headers)
        if msg_response.status_code != 200:
            error_msg = (
                f"Msg failed with status {msg_response.status_code}: {msg_response.text}"
            )
            cloud_logger.error(error_msg)
            raise ExternalAPIError(error_msg)
        return msg_response.json().get("response")
    except RequestException as e:
        error_msg = f"Request exception occurred: {e}"
        cloud_logger.error(error_msg)
        raise ExternalAPIError(error_msg)
    except Exception as e:
        cloud_logger.error(f"Unexpected error: {e}")
        return "Unexpected error occurred"


@functions_framework.http
def whatsapp_midleware_api(req):
    if req.method == "OPTIONS":
        return ("", 204, {
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Allow-Methods": "POST",
            "Access-Control-Allow-Headers": "Authorization, Content-Type",
            "Access-Control-Max-Age": "3600",
        })

    if req.method != 'POST':
        return create_response(405, error="Method Not Allowed")

    try:
        json_data = req.get_json(silent=True)

        if not json_data:
            raise BadRequest("Missing JSON body")

        msg_text = json_data.get("msg_text")
        receiver_number = json_data.get("receiver_number")

        reply_message = pass_message_to_agent(msg_text,receiver_number)
        send_reply(receiver_number,reply_message)
        return create_response(200, message="Success", data={})

    except Exception as e:
        cloud_logger.error(f"Unhandled Exception: {e}")
        return create_response(500, error="Internal Server Error")


def create_response(status, message=None, error=None, data=None):
    payload = {
        "success": status < 400,
        "message": message,
        "error": error,
        "data": data
    }
    response_data = {k: v for k, v in payload.items() if v is not None}

    response = jsonify(response_data)
    response.status_code = status
    response.headers["Content-Type"] = "application/json"
    response.headers["Access-Control-Allow-Origin"] = "*"
    response.headers["Access-Control-Allow-Headers"] = "Authorization, Content-Type"
    response.headers["Access-Control-Allow-Methods"] = "POST, OPTIONS"
    response.headers["Access-Control-Max-Age"] = "3600"
    return response
