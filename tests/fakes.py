"""Stand-ins for outbound HTTP and the language model."""
import copy
import uuid
from dataclasses import dataclass, field

from providers.base import Message, ModelReply, ToolCall, Usage


@dataclass
class FakeResponse:
    status_code: int = 200
    body: object = field(default_factory=dict)
    content: bytes = b""

    @property
    def ok(self):
        return 200 <= self.status_code < 300

    def json(self):
        if isinstance(self.body, (dict, list)):
            return self.body
        raise ValueError("not json")


class FakeHttp:
    """Replaces requests.post. Routes match by URL prefix; every call is recorded."""

    def __init__(self):
        self.routes = {}
        self.calls = []

    def route(self, prefix, status=200, body=None, content=b""):
        self.routes[prefix] = FakeResponse(status, {} if body is None else body, content)

    def __call__(self, url, json=None, data=None, headers=None, timeout=None, **_):
        assert timeout, f"request to {url} has no timeout"
        self.calls.append({"url": url, "json": json, "data": data, "headers": headers or {}, "timeout": timeout})
        for prefix, response in self.routes.items():
            if url.startswith(prefix):
                return response
        return FakeResponse(404, {})

    def to(self, prefix):
        return [c for c in self.calls if c["url"].startswith(prefix)]


def say(text, stop="end"):
    return ModelReply(Message("assistant", text=text, raw=[{"type": "text", "text": text}], provider="fake"), stop,
                      Usage(10, 5, 0, 0))


def use(*calls):
    """A reply asking for tools, given as (name, arguments) pairs."""
    tool_calls = [ToolCall(f"call_{uuid.uuid4().hex[:8]}", name, arguments) for name, arguments in calls]
    return ModelReply(Message("assistant", tool_calls=tool_calls, raw=[{"type": "tool_use"}], provider="fake"),
                      "tool_use", Usage(10, 5, 0, 0))


class FakeModel:
    """Plays back scripted replies (or raises scripted errors) and records what it was sent."""
    name = "fake:model"

    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls = []

    def complete(self, system, tools, messages, timeout):
        self.calls.append({"system": system, "tools": tools, "messages": copy.deepcopy(messages), "timeout": timeout})
        reply = self.replies.pop(0) if self.replies else say("Hello!")
        if isinstance(reply, Exception):
            raise reply
        return reply
