from flask import Flask, jsonify,abort
import functions_framework
from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter
import jwt
import requests
from google.cloud import logging as cloud_logging
import logging
import os
import datetime
import requests
from requests.exceptions import RequestException

JWT_SECRET = os.environ["JWT_SECRET"]
PUSH_TOKEN = os.environ["PUSH_TOKEN"]
JWT_ALG = "HS256"
WEBSOCKET_SERVER_URL = os.environ["WEBSOCKET_SERVER_URL"]
AGENT_URL = os.environ["AGENT_URL"]

ALLOWED_ORIGINS = os.environ["ALLOWED_ORIGINS"].split(",")


client = cloud_logging.Client()
handler = client.get_default_handler()
cloud_logger = logging.getLogger('cloudLogger')
cloud_logger.setLevel(logging.INFO)
cloud_logger.addHandler(handler)
metadata_url = "http://metadata.google.internal/computeMetadata/v1/instance/zone"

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


def datetime_to_string(dt):
    return dt.isoformat()

def string_to_datetime(s):
    return datetime.datetime.fromisoformat(s)


def decode_jwt(token: str):
    try:
        decoded = jwt.decode(token, JWT_SECRET, algorithms=JWT_ALG)
        return decoded
    except jwt.ExpiredSignatureError:
        return {"success": False, "error": "Token has expired"}
    except jwt.InvalidTokenError:
        return {"success": False, "error": "Invalid token"}

def pass_message(message,session_id):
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
def send_message(req):
    origin = req.headers.get("Origin")
    if req.method == "OPTIONS":
        return ("", 204, {
            "Access-Control-Allow-Origin": origin if origin in ALLOWED_ORIGINS else "",
            "Access-Control-Allow-Methods": "POST",
            "Access-Control-Allow-Headers": "Authorization, Content-Type",
            "Access-Control-Max-Age": "3600",
        })

    if req.method != 'POST':
        return create_response(405, error="Method Not Allowed")
    if origin not in ALLOWED_ORIGINS:
        return create_response(403, error="Forbidden")

    auth_header = req.headers.get('Authorization')
    if not auth_header or not auth_header.startswith("Bearer "):
        return create_response(401, error="Unauthorized")
    try:
        token = auth_header.split(" ")[1]
        decoded_payload = decode_jwt(token)
        session_id = decoded_payload.get('sub')

        if origin != decoded_payload.get("origin"):
             raise UnauthorizedAccess("Unauthorized Access")

        request_json = req.get_json(silent=True)
        message = request_json.get('message')

        if not message:
            raise BadRequest("Missing required fields")


        reply_message = pass_message(message, session_id)

        try:
            with requests.Session() as s:
                s.post(
                    WEBSOCKET_SERVER_URL,
                    json={"session_id": session_id, "message": reply_message},
                    headers={"Authorization": f"Bearer {PUSH_TOKEN}"},
                    timeout=10
                ).raise_for_status()
        except Exception as e:
            cloud_logger.error(f"WS Push Failed: {e}")

        return create_response(200, message="Success", data=reply_message)


    except InvalidToken as e:
        return create_response(401, error=str(e))

    except BadRequest as e:
        return create_response(400, error=str(e))

    except DataNotFound as e:
        return create_response(404, error=str(e))

    except UnauthorizedAccess as e:
        return create_response(403, error=str(e))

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
