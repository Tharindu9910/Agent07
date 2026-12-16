"""OpenAI adapter, on the official openai SDK and the Responses API."""
import json

import openai

from common.config import env
from common.errors import UpstreamError
from common.logs import get_logger

from .base import Message, ModelReply, ToolCall, ToolSpec, Usage

log = get_logger("agent-openai")

PROVIDER = "openai"
# Reasoning tokens count against this too.
MAX_OUTPUT_TOKENS = 8192
# Why a response stopped early; anything else is treated as cut off.
INCOMPLETE = {"content_filter": "refusal"}


class OpenAIModel:
    def __init__(self, client=None):
        self.model = env("AGENT_MODEL", "gpt-6-luna")
        self.effort = env("AGENT_EFFORT", "low")
        self.name = f"{PROVIDER}:{self.model}"
        # Reads OPENAI_API_KEY from the environment.
        self.client = client or openai.OpenAI(max_retries=1)

    def complete(self, system: str, tools: list[ToolSpec], messages: list[Message], timeout: float) -> ModelReply:
        request = {
            "model": self.model,
            "instructions": system,
            "input": [item for message in messages for item in _to_api(message)],
            "tools": [{"type": "function", "name": t.name, "description": t.description,
                       "parameters": t.schema, "strict": False} for t in tools],
            "reasoning": {"effort": self.effort},
            "max_output_tokens": MAX_OUTPUT_TOKENS,
            # Conversations hold customer data and are kept in our own database, so OpenAI keeps nothing.
            "store": False,
        }
        try:
            response = self.client.with_options(timeout=timeout).responses.create(**request)
        except openai.OpenAIError as err:
            # Never log the body: it can quote the conversation.
            log.error("OpenAI request failed: %s status=%s request_id=%s", type(err).__name__,
                      getattr(err, "status_code", None), getattr(err, "request_id", None))
            raise UpstreamError() from None
        if response.status == "failed":
            log.error("OpenAI response failed: code=%s id=%s", getattr(response.error, "code", None), response.id)
            raise UpstreamError()
        return _from_api(response)


def _to_api(message: Message) -> list[dict]:
    if message.role == "assistant":
        if message.raw and message.provider == PROVIDER:
            # Unchanged, so reasoning items (encrypted, since store is off) stay valid.
            return message.raw
        items = [{"role": "assistant", "content": message.text}] if message.text else []
        items += [{"type": "function_call", "call_id": c.id, "name": c.name, "arguments": json.dumps(c.arguments)}
                  for c in message.tool_calls]
        return items
    if message.tool_results:
        return [{"type": "function_call_output", "call_id": r.call_id, "output": r.content}
                for r in message.tool_results]
    return [{"role": "user", "content": message.text}]


def _arguments(text: str) -> dict:
    try:
        value = json.loads(text or "{}")
    except ValueError:
        value = None
    # Anything else is left for catalog.run to reject as invalid arguments.
    return value if isinstance(value, dict) else {}


def _from_api(response) -> ModelReply:
    items = list(response.output)
    parts = [part for item in items if item.type == "message" for part in item.content]
    message = Message(
        role="assistant",
        text="".join(part.text for part in parts if part.type == "output_text").strip(),
        tool_calls=[ToolCall(item.call_id, item.name, _arguments(item.arguments))
                    for item in items if item.type == "function_call"],
        raw=[item.to_dict(mode="json") for item in items],
        provider=PROVIDER,
    )
    if response.status == "incomplete":
        reason = getattr(response.incomplete_details, "reason", None)
        stop = INCOMPLETE.get(reason, "max_tokens")
    elif any(part.type == "refusal" for part in parts):
        stop = "refusal"
    elif message.tool_calls:
        stop = "tool_use"
    else:
        stop = "end"
    return ModelReply(message=message, stop=stop, usage=_usage(response.usage))


def _usage(usage) -> Usage:
    if usage is None:
        return Usage()
    details = usage.input_tokens_details
    cached = getattr(details, "cached_tokens", 0) or 0
    written = getattr(details, "cache_write_tokens", 0) or 0
    # OpenAI's input_tokens includes cached and cache-written tokens; Usage counts them apart.
    return Usage(max(usage.input_tokens - cached - written, 0), usage.output_tokens, cached, written)
