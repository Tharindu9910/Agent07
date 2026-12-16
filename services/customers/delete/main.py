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
import jwt

client = cloud_logging.Client()
handler = client.get_default_handler()
cloud_logger = logging.getLogger('cloudLogger')
cloud_logger.setLevel(logging.INFO)
cloud_logger.addHandler(handler)


metadata_url = "http://metadata.google.internal/computeMetadata/v1/instance/zone"
SECRET_KEY = os.environ["SECRET_KEY"]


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

def delete_customer(db,nic: str):
    try:
        customer_ref = db.collection('customers').document(nic)
        customer_ref.delete()
    except Exception as e:
        cloud_logger.error(f"Unexpected error: {nic}: {e}")
        raise

@functions_framework.http
def remove_customer(req):
    """
    Google Cloud Function for initializing user data based on email authentication.
    Handles CORS preflight requests, token verification, and user record creation or update in Firestore.
    """
    if req.method == "OPTIONS":
        headers = {
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Allow-Methods": "GET, POST, PUT, DELETE, OPTIONS",
            "Access-Control-Allow-Headers": "Authorization, Content-Type",
            "Access-Control-Max-Age": "3600",
        }
        return "", 204, headers

    headers = {
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Allow-Headers": "Authorization, Content-Type"
    }

    if req.method != 'DELETE':
        return create_response(405, error="Method Not Allowed")

    try:
        auth_header = req.headers.get('Authorization')

        if not auth_header or not auth_header.startswith('Bearer '):
            raise InvalidToken("Missing or invalid Authorization header")

        user_id, decoded_token = decode_jwt(auth_header)
        if user_id is None:
            raise InvalidToken("Token verification failed")

        request_arg=req.args

        if not request_arg:
            raise BadRequest("Missing JSON body")

        nic=request_arg.get('nic')
        if not nic:
            raise BadRequest("Missing required fields")

        db = firestore.Client(project=os.getenv("GCP_PROJECT"), database=os.getenv("FIRESTORE_DATABASE", "(default)"))
        delete_customer(db,nic)
        return create_response(200, message="Customer Removed", data="Successful")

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
