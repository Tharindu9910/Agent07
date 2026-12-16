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
from google.cloud import tasks_v2
import json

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
MIDDLEWARE_API = os.environ["WHATSAPP_MIDDLEWARE_URL"]

PROJECT_ID = os.environ["GCP_PROJECT"]
REGION = os.environ["REGION"]
QUEUE_NAME = os.getenv("QUEUE_NAME","whatsapp-queue")

BUSINESS_NUMBER = os.environ["WHATSAPP_BUSINESS_NUMBER"]

client = tasks_v2.CloudTasksClient()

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


@functions_framework.http
def receive_whatsapp_msg(req):
    """
    Google Cloud Function for initializing user data based on email authentication.
    Handles CORS preflight requests, token verification, and user record creation or update in Firestore.
    """
    if req.method == "GET":
        mode = req.args.get("hub.mode")
        token = req.args.get("hub.verify_token")
        challenge = req.args.get("hub.challenge")

        if mode == "subscribe" and token == VERIFY_KEY:
            return challenge, 200
        else:
            return "Verification failed", 403

    if req.method == "POST":
        data = req.get_json(silent=True)
    try:
        if data and "entry" in data:
            for entry in data["entry"]:
                for change in entry.get("changes", []):
                    value = change.get("value", {})
                    messages = value.get("messages", [])
                    for message in messages:
                        message_id = message["id"]
                        from_number = message["from"]
                        if from_number == BUSINESS_NUMBER:
                            continue
                        text = message.get("text", {}).get("body", "")
                        if not text:
                            continue
                        show_typing_indicator(message_id)

                        parent = client.queue_path(PROJECT_ID, REGION, QUEUE_NAME)
                        msg_data = {
                            "receiver_number":from_number,
                            "msg_text": text
                        }
                        task = {
                            "http_request": {
                                "http_method": tasks_v2.HttpMethod.POST,
                                "url": MIDDLEWARE_API,
                                "headers": {"Content-Type": "application/json"},
                                "body": json.dumps(msg_data).encode(),
                            }
                        }

                        client.create_task(parent=parent, task=task)

        return jsonify({"status": "ok"}), 200

    except Exception as e:
        cloud_logger.error(f"Unhandled Exception: {e}")
        return jsonify({"error": "Unexpected error"}), 500
