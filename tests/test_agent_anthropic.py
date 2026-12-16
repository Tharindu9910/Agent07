"""The Claude adapter, driven through the real SDK with a mock transport. No network, no key."""
import json
import logging

import anthropic
import httpx2
import pytest

import catalog
from common.config import ConfigError
from common.errors import UpstreamError
from providers.anthropic import ClaudeModel
from providers.base import Message, ToolCall, ToolResult

SYSTEM = "Be helpful."
THINKING = {"type": "thinking", "thinking": "", "signature": "sig"}
TEXT = {"type": "text", "text": "Hello"}
TOOL_USE = {"type": "tool_use", "id": "toolu_1", "name": "send_otp", "input": {"phone_number": "0771234567"}}
FALLBACK = {"type": "fallback", "from": {"model": "claude-opus-5-5"}, "to": {"model": "claude-opus-4-8"},
            "trigger": {"type": "refusal", "category": "cyber"}}


class Api:
    """Answers the SDK's HTTP requests and records them."""

    def __init__(self, content=(TEXT,), stop_reason="end_turn", status=200):
        self.content, self.stop_reason, self.status = list(content), stop_reason, status
        self.requests = []

    def __call__(self, request):
        self.requests.append(request)
        if self.status != 200:
            return httpx2.Response(self.status, json={
                "type": "error", "error": {"type": "api_error", "message": "secret customer text"}})
        return httpx2.Response(200, json={
            "id": "msg_1", "type": "message", "role": "assistant", "model": "claude-opus-5-5",
            "content": self.content, "stop_reason": self.stop_reason, "stop_sequence": None,
            "usage": {"input_tokens": 7, "output_tokens": 3, "cache_read_input_tokens": 5},
        })

    @property
    def body(self):
        return json.loads(self.requests[-1].content)


def model_for(api):
    http_client = anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(api))
    return ClaudeModel(anthropic.Anthropic(api_key="test-key", max_retries=0, http_client=http_client))


def ask(model, messages=None):
    return model.complete(SYSTEM, catalog.SPECS, messages or [Message("user", text="hi")], timeout=20)


def test_request_shape():
    api = Api()
    reply = ask(model_for(api))
    body = api.body
    assert body["model"] == "claude-opus-5-5" and body["max_tokens"] == 4096 and body["system"] == SYSTEM
    assert body["output_config"] == {"effort": "medium"} and body["cache_control"] == {"type": "ephemeral"}
    assert body["messages"] == [{"role": "user", "content": "hi"}]
    assert [t["name"] for t in body["tools"]] == list(catalog.TOOLS)
    assert not any("session_id" in json.dumps(t["input_schema"]) for t in body["tools"])
    assert body["fallbacks"] == "default"
    assert "server-side-fallback-2026-07-01" in api.requests[-1].headers["anthropic-beta"]
    assert "thinking" not in body and "temperature" not in body
    assert reply.stop == "end" and reply.message.text == "Hello"
    assert (reply.usage.input_tokens, reply.usage.cache_read_tokens, reply.usage.cache_write_tokens) == (7, 5, 0)


def test_settings_from_the_environment(monkeypatch):
    monkeypatch.setenv("AGENT_MODEL", "claude-haiku-5-5")
    monkeypatch.setenv("AGENT_EFFORT", "low")
    monkeypatch.setenv("AGENT_FALLBACK", "")
    api = Api()
    model = model_for(api)
    ask(model)
    assert model.name == "anthropic:claude-haiku-5-5"
    assert api.body["model"] == "claude-haiku-5-5" and api.body["output_config"] == {"effort": "low"}
    assert "fallbacks" not in api.body and "anthropic-beta" not in api.requests[-1].headers


def test_bad_fallback_setting(monkeypatch):
    monkeypatch.setenv("AGENT_FALLBACK", "some-model")
    with pytest.raises(ConfigError):
        model_for(Api())


@pytest.mark.parametrize("stop_reason,expected", [
    ("end_turn", "end"), ("stop_sequence", "end"), ("tool_use", "tool_use"), ("max_tokens", "max_tokens"),
    ("refusal", "refusal"), ("model_context_window_exceeded", "max_tokens")])
def test_stop_reasons(stop_reason, expected):
    assert ask(model_for(Api(stop_reason=stop_reason))).stop == expected


def test_claude_blocks_are_replayed_unchanged():
    api = Api(content=[THINKING, TOOL_USE], stop_reason="tool_use")
    model = model_for(api)
    reply = ask(model)
    assert reply.message.tool_calls == [ToolCall("toolu_1", "send_otp", {"phone_number": "0771234567"})]
    ask(model, [Message("user", text="hi"), reply.message,
                Message("user", tool_results=[ToolResult("toolu_1", "sent", is_error=False)])])
    assert api.body["messages"][1] == {"role": "assistant", "content": [THINKING, TOOL_USE]}
    assert api.body["messages"][2] == {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "toolu_1", "content": "sent", "is_error": False}]}


def test_other_messages_are_rebuilt_from_neutral_fields():
    api = Api()
    ask(model_for(api), [
        Message("user", text="hi"),
        Message("assistant", text="Checking", tool_calls=[ToolCall("c1", "send_otp", {"phone_number": "1"})],
                raw=[{"type": "something_else"}], provider="other"),
        Message("user", tool_results=[ToolResult("c1", "no", is_error=True)]),
    ])
    assert api.body["messages"][1] == {"role": "assistant", "content": [
        {"type": "text", "text": "Checking"},
        {"type": "tool_use", "id": "c1", "name": "send_otp", "input": {"phone_number": "1"}}]}


def test_declined_output_before_a_fallback_is_not_run_or_replayed():
    api = Api(content=[THINKING, TOOL_USE, FALLBACK, TEXT])
    reply = ask(model_for(api))
    assert reply.message.tool_calls == [] and reply.message.text == "Hello"
    assert [block["type"] for block in reply.message.raw] == ["fallback", "text"]
    assert reply.message.raw[0]["from"] == {"model": "claude-opus-5-5"}


@pytest.mark.parametrize("status", [400, 429, 500])
def test_api_errors_are_hidden(status, caplog):
    with caplog.at_level(logging.ERROR), pytest.raises(UpstreamError):
        ask(model_for(Api(status=status)))
    assert "status=" + str(status) in caplog.text and "secret customer text" not in caplog.text
