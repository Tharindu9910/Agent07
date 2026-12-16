from flask import Flask, jsonify,abort
import functions_framework
import requests
from requests.exceptions import RequestException,ConnectionError
import os
import re
import logging
from google.cloud import logging as cloud_logging
from datetime import datetime, timedelta, timezone

client = cloud_logging.Client()
handler = client.get_default_handler()
cloud_logger = logging.getLogger('cloudLogger')
cloud_logger.setLevel(logging.INFO)
cloud_logger.addHandler(handler)

VALIDATE_OPT = os.environ["OTP_VALIDATE_URL"]

class InvalidToken(Exception): pass
class BadRequest(Exception): pass
class UnauthorizedAccess(Exception):
    """Raised when unauthorized user request."""
    pass
class BadRequestError(Exception):
    """Raised when the request is invalid or missing required data."""
    pass
class ExternalAPIError(Exception):
    """Raised when External api error occurs"""
    pass


def format_phone_number(phone: str) -> dict:
    if not phone or not isinstance(phone, str):
        return {"valid": False, "formatted": None, "error": "Phone must be a non-empty string"}

    phone = re.sub(r"\D", "", phone)

    if phone.startswith("0"):
        phone = "94" + phone[1:]
    elif phone.startswith("94"):
        pass  # already correct
    elif len(phone) == 9:
        phone = "94" + phone
    else:
        return {"valid": False, "formatted": None, "error": "Invalid format or country code"}

    if not re.match(r"^94\d{9}$", phone):
        return {"valid": False, "formatted": None, "error": "Invalid phone number length"}

    valid_prefixes = [
        "94" + p for p in [
            "71", "72", "75", "76", "77", "78",  # Mobile prefixes
            "11", "21", "23", "24", "25", "26", "27", "31", "32", "33", "34", "35", "36", "37", "38", "41", "45", "47", "51", "52", "54", "55", "57", "63", "65", "66", "67", "81", "91"  # Landline
        ]
    ]
    if not any(phone.startswith(p) for p in valid_prefixes):
        return {"valid": False, "formatted": None, "error": "Unknown prefix"}

    return {"valid": True, "formatted": phone, "error": None}

def verify_otp(phone_number:str,opt:str,forward_headers:dict):
    data_obj = {
        "phone_number": phone_number,
        "otp" : opt
    }
    try:
        response = requests.post(VALIDATE_OPT,json=data_obj, headers=forward_headers)
        if response.status_code != 200:
            if response.status_code == 408:
                raise UnauthorizedAccess("OTP has expired. Please request a new one.")
            if response.status_code == 400:
                raise UnauthorizedAccess("Invalid OTP. Please check and try again.")
            error_msg = (
                f"Failed to verify OTP: {response.status_code}: {response.text}"
            )
            cloud_logger.error(error_msg)
            raise ExternalAPIError("OTP verification failed")

    except RequestException as e:
        error_msg = f"Request exception occurred: {e}"
        cloud_logger.error(error_msg)
        raise ExternalAPIError(error_msg)
    except Exception as e:
        cloud_logger.error(f"Unexpected error: {e}")
        raise ExternalAPIError(e)

@functions_framework.http
def agent_otp_validate(request):
    """
    This is your Functions Framework endpoint for React frontend.
    """
    if request.method == "OPTIONS":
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
    if request.method != 'POST':
        return create_response(405, error="Method Not Allowed")
    try:
        auth_header = request.headers.get('Authorization')

        if not auth_header or not auth_header.startswith('Bearer '):
                raise InvalidToken("Missing or invalid Authorization header")

        forward_headers = {
                "Access-Control-Allow-Origin": "*",
                "Access-Control-Allow-Headers": "Authorization, Content-Type",
                'Authorization': auth_header,
                'Content-Type': 'application/json'
            }

        data = request.get_json()
        if not data or "phone_number" not in data or "otp" not in data:
            return create_response(400, error="Invalid request")

        phone_number = data["phone_number"]
        opt = data["otp"]
        format = format_phone_number(phone_number)
        if format['valid'] is False:
            return create_response(400, error=f"Invalid phone number: {format['error']}")

        formatted_number = format['formatted']
        verify_otp(formatted_number,opt,forward_headers)
        current_time = datetime.now(timezone.utc)

        return create_response(200, message="OTP verified successfully. Authentication complete.", data={
            "verified_at": current_time.isoformat(),})

    except InvalidToken as e:
        return create_response(401, error=str(e))

    except BadRequest as e:
        return create_response(400, error=str(e))

    except ExternalAPIError as e:
        return create_response(400,error=str(e))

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
