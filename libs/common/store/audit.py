"""The append-only record of agent tool calls. Services can add to it, not read or change it."""
import json

from psycopg.types.json import Json

from .pool import execute


def write(session_id: str, tool: str, args: dict, success: bool | None, error: str | None) -> None:
    # json rather than jsonb: model-supplied text may hold characters jsonb refuses,
    # and an audit entry must never be lost to what it records.
    execute("INSERT INTO audit_log (session_id, tool, args, success, error) VALUES (%s, %s, %s, %s, %s)",
            (session_id, tool, Json(args, dumps=lambda value: json.dumps(value, default=str)), success, error))
