"""Answer queued WhatsApp messages: ask the agent, send the reply.

whatsapp/receive puts each message in the whatsapp_jobs table. Any number of
these workers take them (common/store/queue.py): one message per sender at a
time, retried with backoff, and picked up again if a worker dies. Delivery is at
least once, so a worker that dies just after sending can repeat one reply.

Not a web server: nothing calls it. It needs outbound access to the agent and
to Meta. Settings: DATABASE_URL, AGENT_URL, SERVICE_NAME=whatsapp-worker,
SERVICE_KEY_ID, SERVICE_SIGNING_KEY, WHATSAPP_ACCESS_TOKEN,
WHATSAPP_PHONE_NUMBER_ID and WORKER_CONCURRENCY (4).
"""
import os
import signal
import threading
from concurrent.futures import ThreadPoolExecutor

import psycopg
from pydantic import Field, ValidationError

from common import outbound, service_tokens, whatsapp
from common.config import env
from common.errors import UpstreamError
from common.logs import get_logger, mask
from common.models import Strict
from common.store import queue

log = get_logger("whatsapp-worker")
AGENT_TIMEOUT = 60
LEASE_SECONDS = 90  # longer than one job can take: the agent call plus the send
MAX_AGE_SECONDS = 15 * 60  # an answer later than this is worse than none
POLL_SECONDS = 2


class QueuedMessage(Strict):
    receiver_number: str = Field(pattern=r"^\d{8,15}$")
    msg_text: str = Field(min_length=1, max_length=4096)


def handle(job: dict) -> None:
    """Answer one claimed job and record what happened to it."""
    if job["attempts"] > queue.MAX_ATTEMPTS:  # its workers kept dying before they could say why
        return queue.fail(job, "TooManyAttempts")
    if job["age_seconds"] > MAX_AGE_SECONDS:
        log.warning("Message from %s dropped: too old to answer", mask(job["sender"]))
        return queue.fail(job, "Stale")
    try:
        message = QueuedMessage(receiver_number=job["sender"], msg_text=job["body"])
    except ValidationError:
        return queue.fail(job, "InvalidMessage")

    # "wa:" keeps WhatsApp conversations apart from widget session IDs.
    payload = {"conversation_id": f"wa:{message.receiver_number}", "message": message.msg_text}
    try:
        agent = outbound.call_service(env("AGENT_URL"), payload, timeout=AGENT_TIMEOUT)
        reply = outbound.ok_json(agent, "agent").get("response")
        if not isinstance(reply, str) or not reply:
            raise UpstreamError()
        whatsapp.send_text(message.receiver_number, reply)
    except Exception as err:  # whatever went wrong, the job must be retried or given up
        status = queue.retry(job, type(err).__name__)
        log.warning("Message from %s not answered (%s), job now %s",
                    mask(job["sender"]), type(err).__name__, status)
        return None
    queue.complete(job)


def _handle_safely(job: dict) -> None:
    try:
        handle(job)
    except Exception as err:  # the database went away; the lease lapses and the job is retried
        log.error("Job left for another attempt: %s", type(err).__name__)


def run(stop: threading.Event, wake: threading.Event, concurrency: int) -> None:
    """Take jobs until `stop` is set, then finish the ones in hand."""
    running = set()
    with ThreadPoolExecutor(concurrency) as executor:
        while not stop.is_set():
            wake.clear()
            running = {future for future in running if not future.done()}
            jobs = []
            if len(running) < concurrency:
                try:
                    jobs = queue.claim(concurrency - len(running), LEASE_SECONDS)
                except psycopg.Error as err:
                    log.error("Cannot read the queue: %s", type(err).__name__)
            for job in jobs:
                future = executor.submit(_handle_safely, job)
                future.add_done_callback(lambda _: wake.set())
                running.add(future)
            if not jobs:
                wake.wait(POLL_SECONDS)


def listen(stop: threading.Event, wake: threading.Event) -> None:
    """Wake the worker as soon as a job arrives. Polling covers anything missed."""
    while not stop.is_set():
        try:
            with psycopg.connect(env("DATABASE_URL"), autocommit=True, connect_timeout=5,
                                 application_name="whatsapp-worker-listen") as conn:
                conn.execute(f"LISTEN {queue.CHANNEL}")
                while not stop.is_set():
                    for _ in conn.notifies(timeout=1, stop_after=1):
                        wake.set()
        except psycopg.Error as err:
            log.warning("Lost the notification connection: %s", type(err).__name__)
            stop.wait(POLL_SECONDS)


def main():
    concurrency = int(os.getenv("WORKER_CONCURRENCY") or 4)
    # Fail at start-up, not on the first customer, if a setting or key is wrong.
    env("WHATSAPP_ACCESS_TOKEN"), env("WHATSAPP_PHONE_NUMBER_ID"), env("DATABASE_URL")
    service_tokens.mint(outbound.audience_for(env("AGENT_URL")))

    stop, wake = threading.Event(), threading.Event()

    def shut_down(*_):
        stop.set()
        wake.set()

    signal.signal(signal.SIGTERM, shut_down)
    signal.signal(signal.SIGINT, shut_down)
    # PgBouncer in transaction mode cannot LISTEN, so there the worker only polls.
    if os.getenv("DB_PGBOUNCER") != "1":
        threading.Thread(target=listen, args=(stop, wake), daemon=True).start()
    log.info("Worker started, %s at a time", concurrency)
    run(stop, wake, concurrency)
    log.info("Worker stopped")


if __name__ == "__main__":
    main()
