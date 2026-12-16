"""Conversation history in Firestore, and one lock per conversation.

History is append-only within an "epoch": nothing is edited or trimmed. A new
epoch starts after MAX_TURNS messages or MAX_AGE, so long-lived conversations
(WhatsApp) do not grow forever. Each message is its own document.
"""
import json
import uuid
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone

from google.api_core.exceptions import AlreadyExists

from common import db
from common.errors import Conflict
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
    locks = db.client().collection("conversation_locks")
    ref = locks.document(conversation_id)
    owner = uuid.uuid4().hex
    entry = {"owner": owner, "expires_at": _now() + LOCK_TTL}
    try:
        ref.create(entry)
    except AlreadyExists:
        held = ref.get().to_dict()
        if not held or held["expires_at"] > _now():
            raise Conflict(BUSY)
        try:
            # The holder died. Only one caller can create the takeover claim for it.
            locks.document(f"{conversation_id}.{held['owner']}").create(entry)
        except AlreadyExists:
            raise Conflict(BUSY)
        ref.set(entry)
    try:
        yield
    finally:
        current = ref.get().to_dict()
        if current and current["owner"] == owner:
            ref.delete()


@dataclass
class Conversation:
    id: str
    epoch: str
    started_at: datetime
    turns: int = 0
    usage: dict = field(default_factory=dict)
    messages: list[Message] = field(default_factory=list)


def _decode(text: str) -> Message:
    data = json.loads(text)
    data["tool_calls"] = [ToolCall(**call) for call in data["tool_calls"]]
    data["tool_results"] = [ToolResult(**result) for result in data["tool_results"]]
    return Message(**data)


def load(conversation_id: str, fingerprint: str) -> Conversation:
    """The current epoch of a conversation, or a new empty one."""
    snapshot = db.client().collection("conversations").document(conversation_id).get()
    record = snapshot.to_dict() if snapshot.exists else {}
    if not record or record["turns"] >= MAX_TURNS or _now() - record["started_at"] >= MAX_AGE:
        return Conversation(conversation_id, uuid.uuid4().hex, _now(), usage=record.get("usage", {}))

    stored = db.client().collection("conversation_messages").where("epoch", "==", record["epoch"]).stream()
    rows = sorted((doc.to_dict() for doc in stored), key=lambda row: row["seq"])
    messages = [_decode(row["message"]) for row in rows]
    # Provider-specific blocks are only valid under the prompt, tools and model that made them.
    # After any of those change, replay everything up to that point in neutral form.
    stale = max((i for i, row in enumerate(rows) if row["fingerprint"] != fingerprint), default=-1)
    for message in messages[:stale + 1]:
        message.raw = None
    return Conversation(conversation_id, record["epoch"], record["started_at"], record["turns"],
                        record["usage"], messages)


def save(conversation: Conversation, new_messages: list[Message], fingerprint: str, usage: Usage) -> None:
    expires_at = _now() + RETENTION
    store = db.client().collection("conversation_messages")
    for seq, message in enumerate(new_messages, start=len(conversation.messages)):
        # JSON text, not a map: Firestore rejects nested arrays and does not keep key order.
        store.document(f"{conversation.epoch}-{seq:04d}").set({
            "epoch": conversation.epoch, "seq": seq, "fingerprint": fingerprint,
            "message": json.dumps(asdict(message)), "expires_at": expires_at,
        })
    totals = {name: conversation.usage.get(name, 0) + value for name, value in asdict(usage).items()}
    db.client().collection("conversations").document(conversation.id).set({
        "epoch": conversation.epoch, "started_at": conversation.started_at,
        "turns": conversation.turns + 1, "usage": totals, "expires_at": expires_at,
    })
