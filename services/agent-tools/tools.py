"""Tools the support agent calls to look up and change customer data.

The agent runtime passes `session_id`: the conversation ID that send-message
(widget) or the WhatsApp middleware gave it. The model must never supply it, so
leave it out of the tool schemas shown to the model.

Guardrails live here in code, not in the prompt, so a manipulated model cannot
talk its way past them:

- Every tool except send_otp and verify_otp needs the chat session to have
  proved, by a one-time passcode, that it controls the phone number on the
  customer's record. Only otp/validate writes that proof (verified_sessions),
  and it expires after 15 minutes.
- The agent can only block a card or report it lost. Reactivating a card is a
  staff action.
- Contact updates are limited to name, email and address. Phone number, card
  number and status cannot be changed here.
- Results are JSON-safe, with identifiers masked before the model sees them.
- Every call, allowed or refused, is written to audit_log.
"""
import functools
import inspect
import re
import uuid
from datetime import datetime, timezone

from pydantic import ValidationError

from common import db, outbound, phone
from common.config import env
from common.customers import update_customer
from common.errors import BadRequest, HttpError
from common.logs import get_logger, mask
from common.models import NIC_PATTERN, READABLE_FIELDS, SESSION_PATTERN, CustomerContact

log = get_logger("agent-tools")

AGENT_CARD_STATUSES = ("blocked", "lost")
SENSITIVE_ARGS = {"phone_number", "nic", "card_id", "otp"}
MASKED_FIELDS = {"nic", "phone_number", "card_number"}


class ToolDenied(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


def _audit(session_id: str, tool: str, args: dict, result: dict) -> None:
    safe_args = {k: ("***" if k == "otp" else mask(v)) if k in SENSITIVE_ARGS else v for k, v in args.items()}
    db.client().collection("audit_log").document(uuid.uuid4().hex).set({
        "at": datetime.now(timezone.utc), "session_id": session_id, "tool": tool, "args": safe_args,
        "success": result.get("success"), "error": result.get("error"),
    })


def tool(fn):
    """Validate the session ID, turn every failure into a JSON-safe result, and audit the call."""
    signature = inspect.signature(fn)

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        bound = signature.bind(*args, **kwargs)
        session_id = str(bound.arguments.get("session_id", ""))
        try:
            if not re.fullmatch(SESSION_PATTERN, session_id):
                raise ToolDenied("invalid_session", "This conversation cannot use account tools.")
            result = {"success": True, **fn(*args, **kwargs)}
        except ToolDenied as denied:
            result = {"success": False, "error": denied.code, "message": denied.message}
        except HttpError as err:
            result = {"success": False, "error": "request_failed", "message": err.message}
        except Exception:
            log.exception("Tool %s failed", fn.__name__)
            result = {"success": False, "error": "internal_error",
                      "message": "Something went wrong. Please try again later."}
        args_for_audit = {k: v for k, v in bound.arguments.items() if k != "session_id"}
        _audit(session_id, fn.__name__, args_for_audit, result)
        return result

    return wrapper


# ---- guards ----

def _verified_phone(session_id: str) -> str:
    proof = db.client().collection("verified_sessions").document(session_id).get()
    record = proof.to_dict() if proof.exists else None
    if not record or not record.get("expires_at") or record["expires_at"] < datetime.now(timezone.utc):
        raise ToolDenied("verification_required",
                         "Ask the customer for their phone number and verify it with a one-time passcode first.")
    return record["phone_number"]


def _require_owner(session_id: str, customer: dict) -> None:
    verified = _verified_phone(session_id)
    try:
        owner = phone.normalize(customer.get("phone_number", ""))
    except BadRequest:
        owner = None
    if owner != verified:
        raise ToolDenied("not_owner", "The verified phone number does not match this account.")


def _customer_by(field: str, value: str):
    if field == "nic":
        if not re.fullmatch(NIC_PATTERN, value):
            return None
        snapshot = db.client().collection("customers").document(value).get()
        return snapshot if snapshot.exists else None
    matches = list(db.client().collection("customers").where(field, "==", value).limit(1).stream())
    return matches[0] if matches else None


def _owned_customer(session_id: str, field: str, value: str):
    snapshot = _customer_by(field, value) if value else None
    if snapshot is None:
        # Same answer as a mismatch, so the tool cannot be used to probe which accounts exist.
        _verified_phone(session_id)
        raise ToolDenied("not_owner", "The verified phone number does not match this account.")
    _require_owner(session_id, snapshot.to_dict())
    return snapshot


def _masked(record: dict, fields) -> dict:
    return {name: mask(record.get(name)) if name in MASKED_FIELDS else record.get(name) for name in fields}


# ---- tools ----

@tool
def send_otp(session_id: str, phone_number: str) -> dict:
    response = outbound.call_service(env("OTP_SEND_URL"), {"phone_number": phone_number, "session_id": session_id})
    if response.status_code == 400:
        raise ToolDenied("invalid_phone", "That phone number is not valid.")
    if response.status_code == 429:
        raise ToolDenied("rate_limited", "Too many codes requested. Ask the customer to try again later.")
    data = outbound.ok_json(response, "otp-send").get("data", {})
    return {"data": {"masked_phone": data.get("masked_phone"), "expires_in": data.get("expires_in")},
            "message": "A one-time passcode was sent by SMS."}


@tool
def verify_otp(session_id: str, phone_number: str, otp: str) -> dict:
    payload = {"phone_number": phone_number, "otp": str(otp), "session_id": session_id}
    response = outbound.call_service(env("OTP_VALIDATE_URL"), payload)
    if response.status_code in (400, 429):
        raise ToolDenied("invalid_code", "That code is wrong or has expired.")
    outbound.ok_json(response, "otp-validate")
    return {"message": "Phone number verified."}


@tool
def read_card_status(session_id: str, card_id: str) -> dict:
    record = _owned_customer(session_id, "card_number", card_id).to_dict()
    return {"status": record.get("status"), "message": "Card status retrieved."}


@tool
def change_card_status(session_id: str, card_id: str, status: str) -> dict:
    status = str(status).strip().lower()
    if status not in AGENT_CARD_STATUSES:
        raise ToolDenied("status_not_allowed", "I can only block a card or report it lost. A staff member can reactivate it.")
    snapshot = _owned_customer(session_id, "card_number", card_id)
    update_customer(snapshot.id, {"status": status}, actor=f"agent:{session_id}")
    return {"status": status, "message": "Card status updated."}


@tool
def read_customer_data(session_id: str, nic: str, fields: list | None = None) -> dict:
    wanted = list(fields or READABLE_FIELDS)
    unknown = [name for name in wanted if name not in READABLE_FIELDS]
    if unknown:
        raise ToolDenied("field_not_allowed", f"These fields cannot be read: {', '.join(map(str, unknown))}.")
    record = _owned_customer(session_id, "nic", str(nic)).to_dict()
    return {"data": _masked(record, wanted), "message": "Customer data retrieved."}


@tool
def update_customer_data(session_id: str, nic: str, update_data: dict) -> dict:
    try:
        changes = CustomerContact.model_validate(update_data or {}).model_dump(exclude_none=True)
    except ValidationError:
        raise ToolDenied("field_not_allowed", "Only name, email and address can be changed here.")
    snapshot = _owned_customer(session_id, "nic", str(nic))
    update_customer(snapshot.id, changes, actor=f"agent:{session_id}")
    return {"data": {"updated_fields": sorted(changes)}, "message": "Customer details updated."}
