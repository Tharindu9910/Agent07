"""Claude adapter, on the official anthropic SDK."""
import os

import anthropic

from common.config import ConfigError, env
from common.errors import UpstreamError
from common.logs import get_logger

from .base import Message, ModelReply, ToolCall, ToolSpec, Usage

log = get_logger("agent-anthropic")

PROVIDER = "anthropic"
MAX_TOKENS = 4096
FALLBACK_BETA = "server-side-fallback-2026-07-01"
STOPS = {"tool_use": "tool_use", "max_tokens": "max_tokens", "refusal": "refusal",
         "model_context_window_exceeded": "max_tokens"}
# After a fallback, these blocks from the model that declined are neither run nor replayed.
DISCARDED_BEFORE_FALLBACK = ("thinking", "redacted_thinking", "tool_use")


class ClaudeModel:
    def __init__(self, client=None):
        self.model = env("AGENT_MODEL", "claude-opus-5-5")
        self.effort = env("AGENT_EFFORT", "medium")
        # "default" lets the API retry a declined request on another model; "" turns that off.
        self.fallback = os.environ.get("AGENT_FALLBACK", "default")
        if self.fallback not in ("default", ""):
            raise ConfigError('AGENT_FALLBACK must be "default" or empty')
        self.name = f"{PROVIDER}:{self.model}"
        # Reads ANTHROPIC_API_KEY from the environment.
        self.client = client or anthropic.Anthropic(max_retries=1)

    def complete(self, system: str, tools: list[ToolSpec], messages: list[Message], timeout: float) -> ModelReply:
        request = {
            "model": self.model,
            "max_tokens": MAX_TOKENS,
            "system": system,
            "tools": [{"name": t.name, "description": t.description, "input_schema": t.schema} for t in tools],
            "messages": [_to_api(message) for message in messages],
            "output_config": {"effort": self.effort},
            "cache_control": {"type": "ephemeral"},
        }
        if self.fallback:
            request.update(betas=[FALLBACK_BETA], fallbacks=self.fallback)
        try:
            response = self.client.with_options(timeout=timeout).beta.messages.create(**request)
        except anthropic.AnthropicError as err:
            # Never log the body: it can quote the conversation.
            log.error("Claude request failed: %s status=%s request_id=%s", type(err).__name__,
                      getattr(err, "status_code", None), getattr(err, "request_id", None))
            raise UpstreamError() from None
        return _from_api(response)


def _to_api(message: Message) -> dict:
    if message.role == "assistant":
        if message.raw and message.provider == PROVIDER:
            # Unchanged, so thinking blocks stay valid and the prompt cache matches.
            return {"role": "assistant", "content": message.raw}
        content = [{"type": "text", "text": message.text}] if message.text else []
        content += [{"type": "tool_use", "id": c.id, "name": c.name, "input": c.arguments} for c in message.tool_calls]
        return {"role": "assistant", "content": content}
    if message.tool_results:
        return {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": r.call_id, "content": r.content, "is_error": r.is_error}
            for r in message.tool_results]}
    return {"role": "user", "content": message.text}


def _from_api(response) -> ModelReply:
    blocks = list(response.content)
    boundary = max((i for i, block in enumerate(blocks) if block.type == "fallback"), default=-1)
    kept = [block for i, block in enumerate(blocks)
            if i >= boundary or block.type not in DISCARDED_BEFORE_FALLBACK]
    message = Message(
        role="assistant",
        text="".join(block.text for block in kept if block.type == "text").strip(),
        tool_calls=[ToolCall(b.id, b.name, b.input) for b in kept if b.type == "tool_use"],
        raw=[block.to_dict(mode="json") for block in kept],
        provider=PROVIDER,
    )
    usage = response.usage
    return ModelReply(
        message=message,
        stop=STOPS.get(response.stop_reason, "end"),
        usage=Usage(usage.input_tokens, usage.output_tokens,
                    usage.cache_read_input_tokens or 0, usage.cache_creation_input_tokens or 0),
    )
