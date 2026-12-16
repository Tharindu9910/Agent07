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
from google.cloud.firestore_v1.base_query import FieldFilter
from typing import Optional, Literal
import jwt
import re

client = cloud_logging.Client()
handler = client.get_default_handler()
cloud_logger = logging.getLogger('cloudLogger')
cloud_logger.setLevel(logging.INFO)
cloud_logger.addHandler(handler)


SECRET_KEY = os.environ["SECRET_KEY"]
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


def decode_jwt(auth_header: str):
    try:
        parts = auth_header.split()
        if len(parts) != 2 or parts[0].lower() != 'bearer':
            return None, "Invalid Authorization header format"
        token = parts[1]
        decoded_token = jwt.decode(token, SECRET_KEY, algorithms=["HS512"])
        user_id = decoded_token['user_id']
        return user_id, decoded_token
    except jwt.ExpiredSignatureError:
        return None, "Token has expired"
    except jwt.InvalidTokenError:
        return None,"Invalid token"
    except Exception as e:
        return None, str(e)


def edit_data(db, nic, data):
    try:
        db_ref = db.collection("customers").document(nic)
        db_ref.update(data)
        updated_data = db_ref.get()
        return updated_data.to_dict()
    except (PermissionDenied, InvalidArgument, GoogleAPICallError) as e:
        cloud_logger.error(f"Internal Firestore error: {e}")
        raise Exception("An internal error occurred. Please try again later.")
    except Exception as e:
        cloud_logger.error(f"Unexpected error: {e}")
        raise

def to_simple_letters(text: str) -> str:
    text = text.lower()
    text = re.sub(r'[^a-z\s]', '', text)
    return text.strip()

@functions_framework.http
def admin_edit_customer_data(req):
    """
    Google Cloud Function for initializing user data based on email authentication.
    Handles CORS preflight requests, token verification, and user record creation or update in Firestore.
    """
    if req.method == "OPTIONS":
        headers = {
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Allow-Methods": "POST",
            "Access-Control-Allow-Headers": "Authorization,Content-Type",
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


        request_arg=req.args
        json_data = req.get_json(silent=True)
        nic=request_arg.get('nic')
        status = json_data.get('status',"")

        if status:
            formatted_status = to_simple_letters(status)
            json_data['status'] = formatted_status

        if not request_arg:
            raise BadRequest("Missing JSON body")
        if not json_data:
            raise BadRequest("Missing JSON body")
        if not nic:
            raise BadRequest("Missing required fields")
        db = firestore.Client(project=os.getenv("GCP_PROJECT"), database=os.getenv("FIRESTORE_DATABASE", "(default)"))

        current_datetime = datetime.now()
        timestamp = firestore.SERVER_TIMESTAMP if current_datetime is None else current_datetime

        json_data['last_update'] = timestamp

        saved_data = edit_data(db, nic,json_data)
        if saved_data:
            return create_response(200, message="Successfully Updated", data=saved_data)
        else:
            return create_response(500, error="Failed to update the data")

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
