"""The provider-neutral shapes the agent loop works with.

A provider adapter turns these into its own API's requests and back. Nothing
outside providers/ may depend on a particular model vendor.
"""
from dataclasses import dataclass, field
from typing import Protocol


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    schema: dict


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict


@dataclass
class ToolResult:
    call_id: str
    content: str
    is_error: bool = False


@dataclass
class Message:
    role: str  # "user" or "assistant"
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    tool_results: list[ToolResult] = field(default_factory=list)
    # The provider's own form of an assistant message, replayed only to that provider.
    raw: list | None = None
    provider: str | None = None


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0


@dataclass
class ModelReply:
    message: Message
    stop: str  # "end", "tool_use", "max_tokens" or "refusal"
    usage: Usage = field(default_factory=Usage)


class ChatModel(Protocol):
    name: str  # provider and model, such as "anthropic:some-model"

    def complete(self, system: str, tools: list[ToolSpec], messages: list[Message], timeout: float) -> ModelReply:
        """One model call. Raise common.errors.UpstreamError if it fails."""
