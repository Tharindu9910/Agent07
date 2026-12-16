"""The WhatsApp queue and the worker that drains it, against real PostgreSQL."""
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from conftest import OWNER_URL, ROOT

sys.path.insert(0, str(ROOT / "apps" / "whatsapp-worker"))
import worker  # noqa: E402

import db_maintenance  # noqa: E402
from common.store import queue  # noqa: E402

SENDER = "94771234567"
AGENT = "https://agent.example"
META = "https://graph.facebook.com"


def add(job_id, sender=SENDER, body="hello"):
    return queue.enqueue(job_id, sender, body)


def claim(limit=10):
    return queue.claim(limit, 90)


def row(database, job_id):
    return database.one("SELECT * FROM whatsapp_jobs WHERE id = %s", job_id)


def make_due(database):
    database.run("UPDATE whatsapp_jobs SET run_at = now(), locked_until = NULL")


# ---- the queue ----

def test_a_redelivered_message_is_queued_once(database):
    assert add("a") and not add("a")
    assert database.one("SELECT count(*) AS n FROM whatsapp_jobs")["n"] == 1


def test_parallel_workers_never_share_a_job():
    for i in range(50):
        add(f"job-{i}", sender=f"9477{i:07}")
    with ThreadPoolExecutor(10) as executor:
        batches = list(executor.map(lambda _: claim(7), range(20)))
    taken = [job["id"] for batch in batches for job in batch]
    assert len(taken) == len(set(taken)) == 50


def test_one_job_per_sender_oldest_first():
    add("first"), add("second"), add("third"), add("other", sender="94770000001")
    taken = claim()
    assert [job["id"] for job in taken] == ["first", "other"]
    assert claim() == []  # "first" is still being answered
    queue.complete(taken[0])
    assert [job["id"] for job in claim()] == ["second"]


def test_a_dead_workers_job_is_taken_over_and_its_late_report_ignored(database):
    add("a")
    [dead] = queue.claim(1, -1)  # a lease that has already lapsed
    [alive] = claim()
    assert alive["attempts"] == 2
    queue.complete(dead)
    assert queue.retry(dead, "Late") is None
    assert row(database, "a")["status"] == "pending"
    queue.complete(alive)
    assert row(database, "a")["status"] == "done"


def test_retries_back_off_then_give_up(database):
    add("a")
    delays = []
    for attempt in range(1, queue.MAX_ATTEMPTS + 1):
        [job] = claim()
        status = queue.retry(job, "UpstreamError")
        assert status == ("failed" if attempt == queue.MAX_ATTEMPTS else "pending")
        delays.append(database.one("SELECT extract(epoch FROM run_at - now()) AS s FROM whatsapp_jobs")["s"])
        assert claim() == []  # not due yet, or given up
        make_due(database)
    assert [round(float(delay)) for delay in delays[:4]] == list(queue.BACKOFF_SECONDS)


def test_a_job_waiting_to_retry_holds_back_the_senders_next_one():
    add("first"), add("second")
    [job] = claim()
    queue.retry(job, "UpstreamError")
    assert claim() == []


def test_a_failed_job_no_longer_blocks_the_sender():
    add("first"), add("second")
    [job] = claim()
    queue.fail(job, "Stale")
    assert [job["id"] for job in claim()] == ["second"]


def test_maintenance_removes_expired_jobs(database):
    add("old"), add("new", sender="94770000001")
    database.run("UPDATE whatsapp_jobs SET expires_at = now() - interval '1 second' WHERE id = 'old'")
    assert db_maintenance.run(OWNER_URL)["whatsapp_jobs"] == 1
    assert row(database, "old") is None and row(database, "new")


# ---- the worker ----

@pytest.fixture
def upstream(http):
    http.route(AGENT, body={"response": "Your card is active."})
    http.route(META, body={})
    return http


def work():
    [job] = claim(1)
    worker.handle(job)


def test_the_agents_reply_is_sent_to_the_sender(upstream, database):
    add("a", body="status?")
    work()
    assert upstream.to(AGENT)[0]["json"] == {"conversation_id": f"wa:{SENDER}", "message": "status?"}
    assert upstream.to(AGENT)[0]["headers"]["Authorization"].startswith("Bearer ")
    assert upstream.to(META)[0]["json"]["to"] == SENDER
    assert upstream.to(META)[0]["json"]["text"] == {"body": "Your card is active."}
    assert row(database, "a")["status"] == "done"


@pytest.mark.parametrize("status, body", [(409, {"error": "busy"}), (500, {}), (200, {"response": ""})])
def test_an_agent_failure_is_retried_without_replying(http, database, status, body):
    http.route(AGENT, status=status, body=body)
    add("a")
    work()
    job = row(database, "a")
    assert (job["status"], job["attempts"], job["last_error"]) == ("pending", 1, "UpstreamError")
    assert not http.to(META)


def test_a_failed_send_is_retried(http, database):
    http.route(AGENT, body={"response": "hi"})
    http.route(META, status=500, body={})
    add("a")
    work()
    assert row(database, "a")["status"] == "pending"


@pytest.mark.parametrize("change, error", [
    ("received_at = now() - interval '1 hour'", "Stale"),
    ("sender = 'not-a-number'", "InvalidMessage"),
    ("attempts = 5", "TooManyAttempts"),
])
def test_jobs_that_must_not_run(upstream, database, change, error):
    add("a")
    database.run(f"UPDATE whatsapp_jobs SET {change}")
    work()
    job = row(database, "a")
    assert (job["status"], job["last_error"]) == ("failed", error)
    assert not upstream.to(AGENT) and not upstream.to(META)


def test_the_loop_drains_the_queue_in_order_and_stops(upstream, database):
    for i in range(3):
        add(f"a{i}", body=f"a{i}")
        add(f"b{i}", sender="94770000001", body=f"b{i}")
    stop, wake = threading.Event(), threading.Event()
    threads = [threading.Thread(target=worker.run, args=(stop, wake, 4)),
               threading.Thread(target=worker.listen, args=(stop, wake))]
    for thread in threads:
        thread.start()
    deadline = time.time() + 10
    while database.one("SELECT count(*) AS n FROM whatsapp_jobs WHERE status = 'done'")["n"] < 6:
        assert time.time() < deadline, "the queue was not drained"
        time.sleep(0.05)
    stop.set(), wake.set()
    for thread in threads:
        thread.join(5)
        assert not thread.is_alive()
    asked = [call["json"]["message"] for call in upstream.to(AGENT)]
    assert [m for m in asked if m.startswith("a")] == ["a0", "a1", "a2"]
    assert [m for m in asked if m.startswith("b")] == ["b0", "b1", "b2"]
