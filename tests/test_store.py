"""The data layer under load and against misuse: what the database itself guarantees."""
import json
import shutil
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Barrier

import pytest
from conftest import OWNER_URL
from psycopg import errors
from psycopg_pool import PoolTimeout

import db_maintenance
from common import otp, ratelimit
from common.errors import BadRequest, Conflict, TooManyRequests
from common.store import conversations, customers, locks, otps, pool, ratelimits, staff
from migrate import MIGRATIONS, ChecksumMismatch, migrate

PHONE = "94771234567"
ALICE = {"nic": "200012345678", "phone_number": "0771234567", "card_number": "4111-0001"}
BOB = {"nic": "199912345678", "phone_number": "0779999999", "card_number": "4111-0002"}


def at_once(count, action):
    """Run action(0..count-1) on threads released together, returning results or raised errors."""
    barrier = Barrier(count)

    def run(index):
        barrier.wait()
        try:
            return action(index)
        except Exception as err:
            return err

    with ThreadPoolExecutor(count) as executor:
        return list(executor.map(run, range(count)))


# ---- concurrency ----

def test_parallel_guesses_are_each_counted(database):
    otps.issue("key", "right", 60)
    assert not any(at_once(20, lambda i: otps.redeem("key", "wrong", max_attempts=100)))
    assert database.one("SELECT attempts FROM otps")["attempts"] == 20


def test_parallel_guesses_cannot_pass_the_attempt_limit(database):
    code = otp.issue(PHONE)
    wrong = "000000" if code != "000000" else "111111"
    results = at_once(20, lambda i: otp.verify(PHONE, wrong))
    assert all(isinstance(result, BadRequest) for result in results)
    with pytest.raises(BadRequest):
        otp.verify(PHONE, code)


def test_a_right_code_works_once_however_many_use_it():
    otps.issue("key", "right", 60)
    results = at_once(20, lambda i: otps.redeem("key", "right", max_attempts=3))
    assert results.count(True) == 1 and results.count(False) == 19


def test_rate_limit_is_exact_under_load(database):
    results = at_once(50, lambda i: ratelimit.hit("scope", "key", limit=30, window=3600))
    assert results.count(None) == 30
    assert sum(isinstance(result, TooManyRequests) for result in results) == 20
    assert database.one("SELECT count FROM rate_limits")["count"] == 50


def test_counter_returns_every_value_once():
    expires = datetime.now(timezone.utc) + timedelta(minutes=1)
    assert sorted(at_once(25, lambda i: ratelimits.hit("key", expires))) == list(range(1, 26))


@pytest.mark.parametrize("left_behind", [None, -1])
def test_only_one_caller_gets_the_lock(database, left_behind):
    if left_behind is not None:  # a dead holder's expired lease
        locks.acquire("chat", "dead", left_behind)
    results = at_once(20, lambda i: locks.acquire("chat", f"owner-{i}", 60))
    assert results.count(True) == 1 and results.count(False) == 19


def test_only_the_owner_releases_a_lock(database):
    assert locks.acquire("chat", "a", 60)
    locks.release("chat", "b")
    assert not locks.acquire("chat", "b", 60)
    locks.release("chat", "a")
    assert locks.acquire("chat", "b", 60)


def test_parallel_creates_never_overwrite():
    results = at_once(10, lambda i: customers.create(dict(ALICE, name=f"writer {i}")))
    assert sum(isinstance(result, dict) for result in results) == 1
    assert sum(isinstance(result, Conflict) for result in results) == 9


def test_parallel_sign_in_failures_lock_the_account(database):
    staff.upsert("a@example.com", "agent", "hash")
    at_once(5, lambda i: staff.record_failure("a@example.com", 5, 900))
    assert staff.get("a@example.com")["locked_until"] > datetime.now(timezone.utc)
    staff.record_failure("a@example.com", 5, 900)  # a straggler must not unlock it
    assert staff.get("a@example.com")["locked_until"] is not None
    assert not staff.record_success("a@example.com")


def save_turn(**changes):
    now = datetime.now(timezone.utc)
    turn = {"epoch": "0" * 32, "started_at": now, "turns": 1, "usage": {}, "first_seq": 0,
            "encoded": [json.dumps({"text": "hi"})], "fingerprint": "f", "expires_at": now + timedelta(hours=1)}
    conversations.save("chat", **{**turn, **changes})


def test_a_turn_is_stored_whole_or_not_at_all(database):
    save_turn()
    with pytest.raises(Conflict):
        save_turn(turns=2, first_seq=0, encoded=['{"text": "other"}', '{"text": "more"}'])
    assert database.one("SELECT count(*) AS n FROM conversation_messages")["n"] == 1
    assert database.one("SELECT turns FROM conversations")["turns"] == 1


def test_message_keys_keep_their_order():
    """Provider blocks are replayed byte for byte, so the column must not reorder them."""
    save_turn(encoded=['{"raw": [{"type": "text", "zz": 1, "a": 2}]}'])
    stored = conversations.messages("0" * 32)[0]["message"]
    assert list(stored["raw"][0]) == ["type", "zz", "a"]


# ---- constraints and permissions ----

def test_card_numbers_are_unique():
    customers.create(ALICE)
    with pytest.raises(Conflict, match="card number"):
        customers.create(dict(BOB, card_number=ALICE["card_number"]))
    customers.create(BOB)
    with pytest.raises(Conflict, match="card number"):
        customers.update(BOB["nic"], {"card_number": ALICE["card_number"]}, "admin")


def test_the_database_refuses_bad_values():
    with pytest.raises(errors.CheckViolation):
        customers.create(dict(ALICE, status="vip"))
    with pytest.raises(errors.CheckViolation):
        staff.upsert("a@example.com", "root", "hash")


def test_only_known_columns_can_change():
    customers.create(ALICE)
    with pytest.raises(ValueError):
        customers.update(ALICE["nic"], {"created_by": "someone else"}, "admin")


def test_every_change_and_delete_is_kept(database):
    customers.create(ALICE)
    customers.update(ALICE["nic"], {"status": "blocked"}, "agent:chat-1")
    assert customers.delete(ALICE["nic"], "admin@example.com")
    assert not customers.delete(ALICE["nic"], "admin@example.com")
    history = database.all("SELECT * FROM customer_history ORDER BY id")
    assert [(h["operation"], h["actor"], h["db_user"]) for h in history] == [
        ("UPDATE", "agent:chat-1", "neoji_app"), ("DELETE", "admin@example.com", "neoji_app")]
    assert history[0]["old_row"]["status"] == "active" and history[0]["new_row"]["status"] == "blocked"


@pytest.mark.parametrize("statement", [
    "SELECT * FROM audit_log",
    "UPDATE audit_log SET success = true",
    "DELETE FROM audit_log",
    "TRUNCATE audit_log",
    "SELECT * FROM audit_log_default",
    "DELETE FROM customer_history",
    "INSERT INTO customer_history (nic, operation, old_row, db_user) VALUES ('x', 'x', '{}', 'x')",
    "ALTER TABLE customers ADD COLUMN extra text",
    "DROP TABLE customers",
    "CREATE TABLE extra (id int)",
])
def test_the_app_role_cannot(statement):
    with pytest.raises(errors.InsufficientPrivilege):
        pool.execute(statement)


def test_the_app_role_has_time_limits():
    settings = {name: pool.fetch_one(f"SHOW {name}")[name]
                for name in ("statement_timeout", "lock_timeout", "idle_in_transaction_session_timeout")}
    assert settings == {"statement_timeout": "5s", "lock_timeout": "2s",
                        "idle_in_transaction_session_timeout": "10s"}


@pytest.mark.parametrize("error,repeatable", [
    (errors.DeadlockDetected(), True), (errors.SerializationFailure(), True), (errors.AdminShutdown(), True),
    (errors.QueryCanceled(), False), (errors.LockNotAvailable(), False), (PoolTimeout(), False),
])
def test_only_passing_failures_are_retried(error, repeatable):
    assert pool._transient(error) is repeatable


# ---- migrations and maintenance ----

def test_migrations_apply_once():
    assert migrate(OWNER_URL) == []


def test_an_edited_migration_is_refused(tmp_path):
    shutil.copytree(MIGRATIONS, tmp_path, dirs_exist_ok=True)
    first = sorted(tmp_path.glob("*.sql"))[0]
    first.write_text(first.read_text() + "\n-- edited")
    with pytest.raises(ChecksumMismatch):
        migrate(OWNER_URL, tmp_path)


def test_maintenance_removes_only_expired_rows(database):
    past, future = (datetime.now(timezone.utc) + timedelta(hours=h) for h in (-1, 1))
    for i in range(5):
        database.add("rate_limits", id=f"old-{i}", count=1, expires_at=past)
    database.add("rate_limits", id="live", count=1, expires_at=future)
    database.add("conversation_locks", conversation_id="chat", owner="x", expires_at=past)

    deleted = db_maintenance.run(OWNER_URL, batch=2)
    assert deleted["rate_limits"] == 5 and deleted["conversation_locks"] == 1
    assert [row["id"] for row in database.all("SELECT id FROM rate_limits")] == ["live"]


def test_new_audit_partitions_take_over_early_rows(database):
    month = database.one(
        "SELECT to_char(date_trunc('month', now() AT TIME ZONE 'UTC') + interval '6 months', 'YYYY_MM') AS m")["m"]
    database.add("audit_log", at=database.one("SELECT now() + interval '6 months' AS t")["t"],
                 session_id="s", tool="t", args="{}")
    where = "SELECT tableoid::regclass::text AS part FROM audit_log"
    assert database.one(where)["part"] == "audit_log_default"
    try:
        database.run("SELECT ensure_audit_partitions(6)")
        assert database.one(where)["part"] == f"audit_log_{month}"
    finally:
        # Leave only the partitions the migration made.
        for row in database.all("""SELECT c.relname FROM pg_inherits i JOIN pg_class c ON c.oid = i.inhrelid
                                   WHERE i.inhparent = 'audit_log'::regclass AND c.relname ~ '_[0-9]{4}_[0-9]{2}$'
                                     AND to_date(right(c.relname, 7), 'YYYY_MM') > now() + interval '3 months'"""):
            database.run(f'DROP TABLE "{row["relname"]}"')
