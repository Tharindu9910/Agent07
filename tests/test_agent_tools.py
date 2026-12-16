"""Agent tool guardrails: nothing about an account is read or changed without OTP proof of ownership."""
import importlib.util
import json
from datetime import datetime, timedelta, timezone

import pytest
from conftest import ROOT

spec = importlib.util.spec_from_file_location("agent_tools", ROOT / "services" / "agent" / "tools.py")
tools = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tools)

SESSION = "chat-1"
OWNER = {"nic": "200012345678", "phone_number": "0771234567", "card_number": "4111-0001",
         "status": "active", "name": "Owner", "email": "owner@example.com"}
OTHER = {"nic": "199912345678", "phone_number": "0779999999", "card_number": "4111-0002", "status": "active"}


@pytest.fixture(autouse=True)
def accounts(database):
    """The two customers; call it with one of them to read the current row."""
    database.add("customers", **OWNER)
    database.add("customers", **OTHER)
    return lambda who: database.one("SELECT * FROM customers WHERE nic = %s", who["nic"])


def verify(database, seconds):
    database.add("verified_sessions", session_id=SESSION, phone_number="94771234567",
                 verified_at=datetime.now(timezone.utc),
                 expires_at=datetime.now(timezone.utc) + timedelta(seconds=seconds))


@pytest.fixture
def verified(database):
    verify(database, 600)


def test_everything_needs_verification(accounts):
    calls = [
        tools.read_card_status(SESSION, OWNER["card_number"]),
        tools.change_card_status(SESSION, OWNER["card_number"], "blocked"),
        tools.read_customer_data(SESSION, OWNER["nic"], ["status"]),
        tools.update_customer_data(SESSION, OWNER["nic"], {"name": "x"}),
    ]
    assert all(result == {"success": False, "error": "verification_required", "message": result["message"]}
               for result in calls)
    assert accounts(OWNER)["status"] == "active" and accounts(OWNER)["name"] == "Owner"


def test_verification_expires(database):
    verify(database, -1)
    assert tools.read_card_status(SESSION, OWNER["card_number"])["error"] == "verification_required"


def test_owner_can_block_own_card(verified, accounts):
    result = tools.change_card_status(SESSION, OWNER["card_number"], " Blocked ")
    assert result["success"] and accounts(OWNER)["status"] == "blocked"
    assert accounts(OWNER)["updated_by"] == f"agent:{SESSION}"


def test_cannot_touch_someone_elses_account(verified, accounts):
    assert tools.change_card_status(SESSION, OTHER["card_number"], "blocked")["error"] == "not_owner"
    assert tools.read_customer_data(SESSION, OTHER["nic"])["error"] == "not_owner"
    assert tools.update_customer_data(SESSION, OTHER["nic"], {"name": "x"})["error"] == "not_owner"
    assert accounts(OTHER)["status"] == "active"


def test_missing_and_existing_accounts_look_the_same(verified):
    missing = tools.read_card_status(SESSION, "9999-9999")
    other = tools.read_card_status(SESSION, OTHER["card_number"])
    assert missing == other


def test_agent_cannot_reactivate_cards(database, verified, accounts):
    database.run("UPDATE customers SET status = 'blocked' WHERE nic = %s", OWNER["nic"])
    result = tools.change_card_status(SESSION, OWNER["card_number"], "active")
    assert result["error"] == "status_not_allowed" and accounts(OWNER)["status"] == "blocked"
    assert tools.change_card_status(SESSION, OWNER["card_number"], "vip")["error"] == "status_not_allowed"


@pytest.mark.parametrize("update", [
    {"phone_number": "0770000000"}, {"status": "active"}, {"card_number": "1"}, {"role": "admin"}, {},
])
def test_contact_updates_are_limited(verified, accounts, update):
    assert tools.update_customer_data(SESSION, OWNER["nic"], update)["error"] == "field_not_allowed"
    assert accounts(OWNER)["phone_number"] == OWNER["phone_number"]


def test_contact_update(verified, accounts):
    result = tools.update_customer_data(SESSION, OWNER["nic"], {"email": "new@example.com"})
    assert result["success"] and accounts(OWNER)["email"] == "new@example.com"


def test_reads_are_masked_and_limited(verified):
    result = tools.read_customer_data(SESSION, OWNER["nic"], ["nic", "phone_number", "name"])
    assert result["data"] == {"nic": "*********678", "phone_number": "*******567", "name": "Owner"}
    assert tools.read_customer_data(SESSION, OWNER["nic"], ["password"])["error"] == "field_not_allowed"


def test_path_like_ids_are_refused(verified):
    assert tools.read_customer_data(SESSION, "../verified_sessions/x")["error"] == "not_owner"
    assert tools.read_card_status("../../x", OWNER["card_number"])["error"] == "invalid_session"


def test_results_are_json_safe_and_audited(database, verified):
    results = [tools.read_card_status(SESSION, OWNER["card_number"]),
               tools.change_card_status(SESSION, OWNER["card_number"], "frozen"),
               tools.verify_otp(SESSION, "0771234567", "123456")]
    for result in results:
        json.dumps(result)
    audit = database.all("SELECT session_id, tool, args, success, error FROM audit_log ORDER BY id")
    assert [entry["tool"] for entry in audit] == ["read_card_status", "change_card_status", "verify_otp"]
    stored = json.dumps(audit, default=str)
    assert "4111-0001" not in stored and "123456" not in stored and "0771234567" not in stored


def test_internal_errors_do_not_leak(monkeypatch, verified):
    def explode(*_):
        raise RuntimeError("database password is hunter2")
    monkeypatch.setattr(tools, "_customer_by", explode)
    result = tools.read_card_status(SESSION, OWNER["card_number"])
    assert result["error"] == "internal_error" and "hunter2" not in json.dumps(result)


def test_otp_tools_pass_the_session(http):
    http.route("https://otp-send.example", body={"data": {"masked_phone": "+9477****567", "expires_in": 120}})
    http.route("https://otp-validate.example", status=400, body={"error": "Invalid or expired code"})
    assert tools.send_otp(SESSION, "0771234567")["success"]
    assert http.to("https://otp-send.example")[0]["json"]["session_id"] == SESSION
    assert tools.verify_otp(SESSION, "0771234567", "000000")["error"] == "invalid_code"
    assert http.to("https://otp-validate.example")[0]["headers"]["Authorization"].startswith("Bearer id-token-for:")
