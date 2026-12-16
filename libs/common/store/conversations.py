"""Conversation history: one row per conversation and one per message."""
from datetime import datetime

from psycopg import errors
from psycopg.types.json import Jsonb

from ..errors import Conflict
from .pool import fetch_all, fetch_one, tx


def get(conversation_id: str) -> dict | None:
    return fetch_one("SELECT epoch, started_at, turns, usage FROM conversations "
                     "WHERE id = %s AND expires_at > now()", (conversation_id,), retry=True)


def messages(epoch) -> list[dict]:
    """The stored messages of one epoch in order, each as {fingerprint, message}."""
    return fetch_all("SELECT fingerprint, message FROM conversation_messages "
                     "WHERE epoch = %s AND expires_at > now() ORDER BY seq", (epoch,), retry=True)


def save(conversation_id: str, *, epoch, started_at: datetime, turns: int, usage: dict,
         first_seq: int, encoded: list[str], fingerprint: str, expires_at: datetime) -> None:
    """Append one turn. It is stored whole or not at all.

    `encoded` holds each message as JSON text. If two writers ever append to the
    same epoch, the (epoch, seq) key rejects the second.
    """
    rows = [(epoch, seq, conversation_id, fingerprint, message, expires_at)
            for seq, message in enumerate(encoded, start=first_seq)]
    try:
        with tx() as conn:
            conn.cursor().executemany(
                "INSERT INTO conversation_messages (epoch, seq, conversation_id, fingerprint, message, expires_at) "
                "VALUES (%s, %s, %s, %s, %s::json, %s)", rows)
            conn.execute("""
                INSERT INTO conversations (id, epoch, started_at, turns, usage, expires_at)
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (id) DO UPDATE SET
                    epoch = excluded.epoch, started_at = excluded.started_at, turns = excluded.turns,
                    usage = excluded.usage, expires_at = excluded.expires_at
            """, (conversation_id, epoch, started_at, turns, Jsonb(usage), expires_at))
    except errors.UniqueViolation:
        raise Conflict("Still working on your last message")
