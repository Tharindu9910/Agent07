import os
import functions_framework
from flask import request, jsonify, abort
import firebase_admin
from firebase_admin import auth
import requests
from requests.exceptions import RequestException,ConnectionError
import logging
from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter
from google.cloud import logging as cloud_logging
from datetime import datetime
from bson import ObjectId
from google.api_core.exceptions import GoogleAPICallError, PermissionDenied, InvalidArgument
from typing import Optional, Literal

client = cloud_logging.Client()
handler = client.get_default_handler()
cloud_logger = logging.getLogger('cloudLogger')
cloud_logger.setLevel(logging.INFO)
cloud_logger.addHandler(handler)

if not firebase_admin._apps:
    firebase_admin.initialize_app()

metadata_url = "http://metadata.google.internal/computeMetadata/v1/instance/zone"

SEND_MSG_URL = f"https://graph.facebook.com/v22.0/{os.environ['WHATSAPP_PHONE_NUMBER_ID']}/messages"
ACCESS_TKN = os.environ["WHATSAPP_ACCESS_TOKEN"]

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

def verify_token(token: str):
    """
    Verifies the Bearer token and returns the user ID and decoded token if valid.
    Returns None and an error message if the token is invalid.
    """
    try:
        parts = token.split()
        if len(parts) != 2 or parts[0].lower() != 'bearer':
            return None, "Invalid Authorization header format"
        id_token = parts[1]
        decoded_token = auth.verify_id_token(id_token)
        uid = decoded_token['uid']  # Extract user ID from the token
        return uid, decoded_token
    except auth.InvalidIdTokenError:
        return None, "Invalid token"
    except auth.ExpiredIdTokenError:
        return None, "Token has expired"
    except auth.RevokedIdTokenError:
        return None, "Token has been revoked"
    except Exception as e:
        return None, str(e)

def send_message(receiver_number, msg_body, forward_headers):
    req_body = {
        "messaging_product": "whatsapp",
        "to": receiver_number,
        "type": "text",
        "text": {
            "body": msg_body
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


@functions_framework.http
def send_whatsapp_msg(req):
    """
    Google Cloud Function for initializing user data based on email authentication.
    Handles CORS preflight requests, token verification, and user record creation or update in Firestore.
    """
    if req.method == "OPTIONS":
        headers = {
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Allow-Methods": "POST",
            "Access-Control-Allow-Headers": "Authorization, Content-Type",
            "Access-Control-Max-Age": "3600",
        }
        return "", 204, headers

    headers = {
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Allow-Headers": "Authorization, Content-Type"
    }

    if req.method != 'POST':
        return create_response(405, error="Method Not Allowed")

    try:
        auth_header = req.headers.get('Authorization')

        if not auth_header or not auth_header.startswith('Bearer '):
            raise InvalidToken("Missing or invalid Authorization header")

        forward_headers = {
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Allow-Headers": "Authorization, Content-Type",
            'Authorization': f'Bearer {ACCESS_TKN}',
            'Content-Type': 'application/json'
        }

        user_id, decoded_token = verify_token(auth_header)
        if user_id is None:
            raise InvalidToken("Token verification failed")

        json_data = req.get_json(silent=True)

        if not json_data:
            raise BadRequest("Missing JSON body")

        msg_body = json_data.get("msg_body")
        receiver_number = json_data.get("receiver_number")

        if not msg_body or not receiver_number:
            raise BadRequest("Missing required fields")

        send_message(receiver_number, msg_body, forward_headers)
        return create_response(200, message="Message Sent Sucessfully", data="SENT")

    except InvalidToken as e:
        return create_response(401, error=str(e))

    except BadRequest as e:
        return create_response(400, error=str(e))

    except DataNotFound as e:
        return create_response(404, error=str(e))

    except ExternalAPIError as e:
        return create_response(500, error=str(e))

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
