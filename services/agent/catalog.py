"""The tools the model is offered: their schemas, argument checks and dispatch.

No schema has a session_id. The loop adds the conversation ID itself, so the
model cannot act as another conversation.
"""
import json

from pydantic import BaseModel, ConfigDict, Field, ValidationError

import tools
from common.models import READABLE_FIELDS
from providers.base import ToolCall, ToolResult, ToolSpec

MAX_RESULT_CHARS = 4000


class Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SendOtp(Args):
    phone_number: str = Field(max_length=32, description="The customer's mobile number, as they gave it.")


class VerifyOtp(Args):
    phone_number: str = Field(max_length=32, description="The number the passcode was sent to.")
    otp: str = Field(max_length=10, description="The six-digit passcode the customer typed.")


class ReadCardStatus(Args):
    card_id: str = Field(max_length=32, description="The card number.")


class ChangeCardStatus(Args):
    card_id: str = Field(max_length=32, description="The card number.")
    status: str = Field(max_length=20, description='"blocked" or "lost".')


class ReadCustomerData(Args):
    nic: str = Field(max_length=20, description="The customer's national ID number.")
    fields: list[str] | None = Field(
        None, max_length=len(READABLE_FIELDS),
        description=f"Which fields to read; leave out for all of: {', '.join(READABLE_FIELDS)}.")


class UpdateCustomerData(Args):
    nic: str = Field(max_length=20, description="The customer's national ID number.")
    update_data: dict[str, str] = Field(description="New values. Only name, email and address can be changed.")


TOOLS = {
    "send_otp": (SendOtp, "Text a one-time passcode to the customer's phone. The first step of verification."),
    "verify_otp": (VerifyOtp, "Check the passcode the customer typed. Verification lasts 15 minutes."),
    "read_card_status": (ReadCardStatus, "Look up a card's status. Needs verification."),
    "change_card_status": (ChangeCardStatus, "Block a card or report it lost. Needs verification. "
                                             "Confirm with the customer first."),
    "read_customer_data": (ReadCustomerData, "Read the customer's record. Needs verification."),
    "update_customer_data": (UpdateCustomerData, "Change the customer's name, email or address. Needs verification."),
}

SPECS = [ToolSpec(name, description, model.model_json_schema()) for name, (model, description) in TOOLS.items()]


def run(call: ToolCall, session_id: str) -> ToolResult:
    """Run one tool call. Always returns a result, so the history stays valid."""
    if call.name not in TOOLS:
        return ToolResult(call.id, "There is no such tool.", is_error=True)
    model = TOOLS[call.name][0]
    try:
        args = model.model_validate(call.arguments)
    except ValidationError as err:
        fields = sorted({".".join(str(part) for part in e["loc"]) or "arguments" for e in err.errors()})
        return ToolResult(call.id, f"Invalid arguments: {', '.join(fields)}", is_error=True)
    result = getattr(tools, call.name)(session_id, **args.model_dump(exclude_none=True))
    content = json.dumps(result, default=str)[:MAX_RESULT_CHARS]
    return ToolResult(call.id, content, is_error=not result.get("success"))
