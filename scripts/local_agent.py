"""Chat with the agent in the terminal, without any cloud account.

    python scripts/local_agent.py          # scripted model: no API key, no cost
    python scripts/local_agent.py --llm    # the real model (OPENAI_API_KEY, billed per use)

The model, voice and WhatsApp settings and keys are read from .env (see
SETTINGS_FROM_ENV_FILE); a variable already set in the shell wins.

What is real: the agent loop, the tool catalog and argument checks, the tools and
their guardrails, conversation history, OTP hashing and expiry, and PostgreSQL.
Start it first, once:

    docker compose up -d --build postgres && python scripts/migrate.py

One test customer is added if missing. Data stays between runs.

What is faked:
- The OTP send and validate services run in-process instead of over HTTP. The
  code is printed here instead of sent by SMS.
- Without --llm, the model is a rule-based script, not an LLM. It picks a tool
  from what you type (phone number, passcode, card number, NIC) and reads back
  the result. It shows the loop and guardrails working, not real conversation.
  With --llm, the model comes from AGENT_PROVIDER and AGENT_MODEL, as in
  production (OpenAI's gpt-6-luna unless set otherwise).
"""
import json
import logging
import os
import re
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "libs"), str(ROOT / "services" / "agent"), str(ROOT / "tests")]

SETTINGS_FROM_ENV_FILE = (
    "AGENT_PROVIDER", "AGENT_MODEL", "AGENT_EFFORT", "AGENT_FALLBACK", "OPENAI_API_KEY", "ANTHROPIC_API_KEY",
    "AGENT_ASSISTANT_NAME", "AGENT_BUSINESS_NAME",
    "DEEPGRAM_API_KEY", "WHATSAPP_ACCESS_TOKEN", "WHATSAPP_APP_SECRET", "WHATSAPP_VERIFY_TOKEN",
    "WHATSAPP_PHONE_NUMBER_ID", "WHATSAPP_BUSINESS_NUMBER",
)


def load_env_file(path: Path = ROOT / ".env") -> None:
    """Only the settings above, so the demo's own local URLs and keys stay as they are.

    A value still containing "change-me" (from .env.example) counts as unset.
    """
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        name, sep, value = line.partition("=")
        name, value = name.strip(), value.strip().strip("'\"")
        if sep and name in SETTINGS_FROM_ENV_FILE and value and "change-me" not in value:
            os.environ.setdefault(name, value)


load_env_file()

os.environ.setdefault("OTP_HASH_KEY", "local-only-otp-hash-key-not-a-secret")
os.environ.setdefault("OTP_SEND_URL", "local://otp-send")
os.environ.setdefault("OTP_VALIDATE_URL", "local://otp-validate")
os.environ.setdefault("DATABASE_URL", "postgresql://neoji_app:neoji_app_local@127.0.0.1:5432/neoji")
os.environ.setdefault("DB_APPLICATION_NAME", "local-demo")

import psycopg  # noqa: E402

from common import otp, phone  # noqa: E402
from common.config import ConfigError  # noqa: E402
from common.errors import HttpError  # noqa: E402
from common.store import customers, sessions  # noqa: E402
from fakes import FakeResponse, say, use  # noqa: E402

import catalog  # noqa: E402
import loop  # noqa: E402
import providers  # noqa: E402
import tools  # noqa: E402

for name in ("agent", "customers"):
    logging.getLogger(name).setLevel(logging.WARNING)  # hide the JSON log lines

CUSTOMER = {
    "nic": "200012345678",
    "name": "Test Customer",
    "phone_number": "0771234567",
    "card_number": "4111-0001",
    "status": "active",
    "email": "test@example.com",
    "address": "1 Example Road",
}

PHONE = re.compile(r"(?<!\d)(?:\+?94|0)7\d{8}(?!\d)")
CODE = re.compile(r"(?<!\d)\d{6}(?!\d)")
CARD = re.compile(r"\b\d{4}-\d{4}\b")
NIC = re.compile(r"(?<!\d)(?:\d{12}|\d{9}[VvXx])(?!\w)")

HELP = ("I'm a scripted stand-in for the model. Try:\n"
        f"  my number is {CUSTOMER['phone_number']}   (sends a passcode)\n"
        "  the 6-digit code          (verifies it)\n"
        f"  status of card {CUSTOMER['card_number']}\n"
        f"  block card {CUSTOMER['card_number']}\n"
        f"  show my details, NIC {CUSTOMER['nic']}\n"
        f"  change my email to new@example.com, NIC {CUSTOMER['nic']}")


# ---- database ----

def prepare_database() -> None:
    """Add the test customer if it is missing; explain how to start the database if it is down."""
    try:
        record = customers.get(CUSTOMER["nic"]) or customers.create(dict(CUSTOMER))
    except psycopg.Error as err:
        raise SystemExit(f"Cannot use the database: {err}\n"
                         "Start it with: docker compose up -d --build postgres && python scripts/migrate.py")
    if record["status"] != CUSTOMER["status"]:
        print(f"Note: the test card is '{record['status']}' from an earlier run.")


# ---- OTP services, in-process ----

def local_service(url: str, payload: dict, **_) -> FakeResponse:
    try:
        number = phone.normalize(payload["phone_number"])
        if url == os.environ["OTP_SEND_URL"]:
            code = otp.issue(number)
            print(f"   [sms to {phone.masked(number)}] your code is {code}")
            return FakeResponse(200, {"data": {"masked_phone": phone.masked(number), "expires_in": otp.TTL_SECONDS}})
        if url == os.environ["OTP_VALIDATE_URL"]:
            otp.verify(number, payload["otp"])
            sessions.verify(payload["session_id"], number, 15 * 60)
            return FakeResponse(200, {"message": "OTP validated"})
    except HttpError as err:
        return FakeResponse(err.status, {"message": err.message})
    return FakeResponse(404, {})


tools.outbound.call_service = local_service


# ---- the scripted model ----

class ScriptedModel:
    """Chooses a tool from the customer's words, then reads the tool's result back."""
    name = "local:scripted"

    def complete(self, system, tools, messages, timeout):
        last = messages[-1]
        if last.tool_results:
            return say(" ".join(self._describe(json.loads(r.content)) if not r.content.startswith("Invalid")
                                else r.content for r in last.tool_results))
        text = last.text
        if code := CODE.search(text):
            number = self._last_phone(messages)
            if not number:
                return say("What's your phone number? I'll send the code to it first.")
            return use(("verify_otp", {"phone_number": number, "otp": code.group()}))
        if number := PHONE.search(text):
            return use(("send_otp", {"phone_number": number.group()}))
        if card := CARD.search(text):
            if re.search(r"\b(block|lost|stolen)\b", text, re.I):
                status = "lost" if re.search(r"\b(lost|stolen)\b", text, re.I) else "blocked"
                return use(("change_card_status", {"card_id": card.group(), "status": status}))
            return use(("read_card_status", {"card_id": card.group()}))
        if nic := NIC.search(text):
            changes = {field: value.strip(" .,")
                       for field, value in re.findall(r"\b(name|email|address) to ([^,]+)", text, re.I)}
            if changes:
                return use(("update_customer_data",
                            {"nic": nic.group(), "update_data": {k.lower(): v for k, v in changes.items()}}))
            return use(("read_customer_data", {"nic": nic.group()}))
        return say(HELP)

    @staticmethod
    def _last_phone(messages):
        for message in reversed(messages):
            for call in message.tool_calls:
                if call.name == "send_otp":
                    return call.arguments["phone_number"]
        return None

    @staticmethod
    def _describe(result):
        message = result.get("message", "")
        if "data" in result and result.get("success"):
            message += " " + json.dumps(result["data"], default=str)
        if "status" in result:
            message += f" Status: {result['status']}."
        return message.strip()


# ---- terminal chat ----

def show_tool_calls(call, session_id):
    print(f"   [tool] {call.name}({json.dumps(call.arguments)})")
    result = run_tool(call, session_id)
    print(f"   [tool] -> {result.content}")
    return result


run_tool = catalog.run
catalog.run = show_tool_calls


LLM_INTRO = (f"Test customer: phone {CUSTOMER['phone_number']}, card {CUSTOMER['card_number']}, "
             f"NIC {CUSTOMER['nic']}. Chat as you would on the website.")


def real_model():
    key = {"openai": "OPENAI_API_KEY", "anthropic": "ANTHROPIC_API_KEY"}[providers.provider_name()]
    if not os.environ.get(key):
        raise SystemExit(f"Set {key} first, for example: export {key}=...")
    return providers.get_model()


def main():
    try:
        model = real_model() if "--llm" in sys.argv[1:] else ScriptedModel()
    except ConfigError as err:
        raise SystemExit(str(err))
    prepare_database()
    conversation = f"local-{uuid.uuid4().hex[:8]}"
    print(f"Local agent ({model.name}), conversation {conversation}. /new starts over, /quit leaves.\n")
    print((HELP if isinstance(model, ScriptedModel) else LLM_INTRO) + "\n")
    while True:
        try:
            text = input("you> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if text == "/quit":
            return
        if text == "/new":
            conversation = f"local-{uuid.uuid4().hex[:8]}"
            print(f"New conversation {conversation}\n")
            continue
        if text:
            try:
                print(f"agent> {loop.run_turn(conversation, text, model)}\n")
            except HttpError as err:
                print(f"agent> [error {err.status}] {err.message}. See the log line above.\n")


if __name__ == "__main__":
    main()
