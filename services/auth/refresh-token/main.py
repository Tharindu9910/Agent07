import os
import functions_framework
from flask import request, jsonify, abort,make_response
import firebase_admin
from firebase_admin import auth
import logging
from google.cloud.firestore_v1.base_query import FieldFilter
from google.cloud import firestore
from google.cloud import logging as cloud_logging
from bson import ObjectId
import time
import jwt
import secrets

client = cloud_logging.Client()
handler = client.get_default_handler()
cloud_logger = logging.getLogger('cloudLogger')
cloud_logger.setLevel(logging.INFO)
cloud_logger.addHandler(handler)

if not firebase_admin._apps:
    firebase_admin.initialize_app()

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

JWT_SECRET = os.environ["JWT_SECRET"]
JWT_ALG = "HS256"
ACCESS_TOKEN_TTL = 600  # seconds
REFRESH_GRACE = 600  # seconds an expired token can still be exchanged

ALLOWED_ORIGINS = os.environ["ALLOWED_ORIGINS"].split(",")

def issue_access_token(session_id: str, origin: str, session_expires_at: int) -> dict:
    payload = {
        "sub": session_id,
        "origin": origin,
        "scope": ["chat:send"],
        "exp": int(time.time()) + ACCESS_TOKEN_TTL,
        "session_expires_at": session_expires_at
    }

    token = jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALG)

    return {
        "access_token": token,
        "expires_in": ACCESS_TOKEN_TTL
    }


def verify_refreshable_token(auth_header: str, origin: str) -> dict:
    """Return the claims of a token this service issued, or raise InvalidToken."""
    scheme, _, token = auth_header.partition(" ")
    if scheme != "Bearer" or not token:
        raise InvalidToken("Missing token")
    try:
        claims = jwt.decode(
            token,
            JWT_SECRET,
            algorithms=[JWT_ALG],
            leeway=REFRESH_GRACE,
            options={"require": ["sub", "exp", "origin", "session_expires_at"]},
        )
    except jwt.InvalidTokenError:
        raise InvalidToken("Invalid or expired token")
    if claims["origin"] != origin:
        raise InvalidToken("Invalid or expired token")
    if claims["session_expires_at"] <= time.time():
        raise InvalidToken("Session has ended")
    return claims


def revoke_session(db,session_id:str):
    try:
        doc_ref = db.collection("widget_sessions").document(session_id)
        doc_ref.set({"revoked":True},merge=True)
        updated_info = doc_ref.get()
        return updated_info.to_dict()

    except Exception as e:
        cloud_logger.error(f"Error revoking session: {e}")
        raise


@functions_framework.http
def refresh_widget_token(req):
    origin = req.headers.get("Origin")
    if req.method == "OPTIONS":
        headers = {
            "Access-Control-Allow-Origin": origin,
            "Access-Control-Allow-Methods": "POST",
            "Access-Control-Allow-Headers": "Authorization,Content-Type",
            "Access-Control-Max-Age": "3600",
        }
        return "", 204, headers

    if origin not in ALLOWED_ORIGINS:
        return create_response(403, error="Forbidden")

    if req.method != 'POST':
        return create_response(405, error="Method Not Allowed")

    headers = {
        "Access-Control-Allow-Origin": origin,
        "Access-Control-Allow-Headers": "Authorization, Content-Type"
    }

    try:
        claims = verify_refreshable_token(req.headers.get("Authorization", ""), origin)

        token_data = issue_access_token(claims["sub"], origin, claims["session_expires_at"])

        return create_response(200, message="Successful", data=token_data)

    except InvalidToken as e:
        return create_response(401, error=str(e))

    except BadRequest as e:
        return create_response(400, error=str(e))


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
