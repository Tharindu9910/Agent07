"""Conversation history in PostgreSQL, and one lock per conversation.

History is append-only within an "epoch": nothing is edited or trimmed. A new
epoch starts after MAX_TURNS messages or MAX_AGE, so long-lived conversations
(WhatsApp) do not grow forever. Each message is its own row.
"""
import json
import uuid
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone

from common.errors import Conflict
from common.store import conversations, locks
from providers.base import Message, ToolCall, ToolResult, Usage

MAX_TURNS = 30
MAX_AGE = timedelta(hours=24)
RETENTION = timedelta(hours=48)
LOCK_TTL = timedelta(seconds=90)
BUSY = "Still working on your last message"


def _now() -> datetime:
    return datetime.now(timezone.utc)


@contextmanager
def locked(conversation_id: str):
    """Hold the conversation while one message is answered; a second one gets a 409."""
    owner = uuid.uuid4().hex
    if not locks.acquire(conversation_id, owner, LOCK_TTL.total_seconds()):
        raise Conflict(BUSY)
    try:
        yield
    finally:
        locks.release(conversation_id, owner)


@dataclass
class Conversation:
    id: str
    epoch: str
    started_at: datetime
    turns: int = 0
    usage: dict = field(default_factory=dict)
    messages: list[Message] = field(default_factory=list)


def _decode(data: dict) -> Message:
    data["tool_calls"] = [ToolCall(**call) for call in data["tool_calls"]]
    data["tool_results"] = [ToolResult(**result) for result in data["tool_results"]]
    return Message(**data)


def load(conversation_id: str, fingerprint: str) -> Conversation:
    """The current epoch of a conversation, or a new empty one."""
    record = conversations.get(conversation_id)
    if not record or record["turns"] >= MAX_TURNS or _now() - record["started_at"] >= MAX_AGE:
        usage = record["usage"] if record else {}
        return Conversation(conversation_id, uuid.uuid4().hex, _now(), usage=usage)

    rows = conversations.messages(record["epoch"])
    messages = [_decode(row["message"]) for row in rows]
    # Provider-specific blocks are only valid under the prompt, tools and model that made them.
    # After any of those change, replay everything up to that point in neutral form.
    stale = max((i for i, row in enumerate(rows) if row["fingerprint"] != fingerprint), default=-1)
    for message in messages[:stale + 1]:
        message.raw = None
    return Conversation(conversation_id, record["epoch"].hex, record["started_at"], record["turns"],
                        record["usage"], messages)


def save(conversation: Conversation, new_messages: list[Message], fingerprint: str, usage: Usage) -> None:
    totals = {name: conversation.usage.get(name, 0) + value for name, value in asdict(usage).items()}
    conversations.save(
        conversation.id,
        epoch=conversation.epoch, started_at=conversation.started_at, turns=conversation.turns + 1,
        usage=totals, first_seq=len(conversation.messages),
        encoded=[json.dumps(asdict(message)) for message in new_messages],
        fingerprint=fingerprint, expires_at=_now() + RETENTION,
    )
