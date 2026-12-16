"""The OpenAI adapter, driven through the real SDK with a mock transport. No network, no key."""
import json
import logging

import httpx2
import openai
import pytest

import catalog
import providers
from common.errors import UpstreamError
from providers.base import Message, ToolCall, ToolResult
from providers.openai import OpenAIModel

SYSTEM = "Be helpful."
REASONING = {"id": "rs_1", "type": "reasoning", "summary": [], "encrypted_content": "opaque"}
TEXT = {"id": "msg_1", "type": "message", "role": "assistant", "status": "completed",
        "content": [{"type": "output_text", "text": "Hello", "annotations": []}]}
CALL = {"id": "fc_1", "type": "function_call", "call_id": "call_1", "name": "send_otp",
        "arguments": '{"phone_number": "0771234567"}', "status": "completed"}
REFUSAL = {"id": "msg_2", "type": "message", "role": "assistant", "status": "completed",
           "content": [{"type": "refusal", "refusal": "No."}]}


class Api:
    """Answers the SDK's HTTP requests and records them."""

    def __init__(self, output=(TEXT,), status="completed", incomplete=None, http_status=200):
        self.output, self.status, self.incomplete, self.http_status = list(output), status, incomplete, http_status
        self.requests = []

    def __call__(self, request):
        self.requests.append(request)
        if self.http_status != 200:
            return httpx2.Response(self.http_status, json={
                "error": {"type": "server_error", "message": "secret customer text"}})
        return httpx2.Response(200, json={
            "id": "resp_1", "object": "response", "created_at": 0, "model": "gpt-6-luna",
            "status": self.status, "output": self.output, "error": None,
            "incomplete_details": {"reason": self.incomplete} if self.incomplete else None,
            "parallel_tool_calls": True, "tool_choice": "auto", "tools": [],
            "usage": {"input_tokens": 20, "output_tokens": 3, "total_tokens": 23,
                      "input_tokens_details": {"cached_tokens": 5, "cache_write_tokens": 2},
                      "output_tokens_details": {"reasoning_tokens": 1}},
        })

    @property
    def body(self):
        return json.loads(self.requests[-1].content)


def model_for(api):
    http_client = openai.DefaultHttpxClient(transport=httpx2.MockTransport(api))
    return OpenAIModel(openai.OpenAI(api_key="test-key", max_retries=0, http_client=http_client))


def ask(model, messages=None):
    return model.complete(SYSTEM, catalog.SPECS, messages or [Message("user", text="hi")], timeout=20)


def test_request_shape():
    api = Api()
    reply = ask(model_for(api))
    body = api.body
    assert body["model"] == "gpt-6-luna" and body["instructions"] == SYSTEM
    assert body["reasoning"] == {"effort": "low"} and body["store"] is False
    assert body["max_output_tokens"] == 8192
    assert body["input"] == [{"role": "user", "content": "hi"}]
    assert [t["name"] for t in body["tools"]] == list(catalog.TOOLS)
    assert all(t["type"] == "function" and t["strict"] is False for t in body["tools"])
    assert not any("session_id" in json.dumps(t["parameters"]) for t in body["tools"])
    assert "temperature" not in body and "previous_response_id" not in body
    assert reply.stop == "end" and reply.message.text == "Hello"
    usage = reply.usage
    assert (usage.input_tokens, usage.output_tokens, usage.cache_read_tokens, usage.cache_write_tokens) == (13, 3, 5, 2)


def test_settings_from_the_environment(monkeypatch):
    monkeypatch.setenv("AGENT_MODEL", "gpt-6.2-sol")
    monkeypatch.setenv("AGENT_EFFORT", "medium")
    api = Api()
    model = model_for(api)
    ask(model)
    assert model.name == "openai:gpt-6.2-sol"
    assert api.body["model"] == "gpt-6.2-sol" and api.body["reasoning"] == {"effort": "medium"}


def test_openai_is_the_default_provider(monkeypatch):
    monkeypatch.delenv("AGENT_PROVIDER", raising=False)
    assert providers.provider_name() == "openai"


@pytest.mark.parametrize("output,status,incomplete,expected", [
    ([TEXT], "completed", None, "end"),
    ([REASONING, CALL], "completed", None, "tool_use"),
    ([REFUSAL], "completed", None, "refusal"),
    ([TEXT], "incomplete", "max_output_tokens", "max_tokens"),
    ([REASONING], "incomplete", "reasoning_deadline_exceeded", "max_tokens"),
    ([], "incomplete", "content_filter", "refusal"),
])
def test_stop_reasons(output, status, incomplete, expected):
    assert ask(model_for(Api(output, status, incomplete))).stop == expected


def test_items_are_replayed_unchanged():
    api = Api(output=[REASONING, CALL])
    model = model_for(api)
    reply = ask(model)
    assert reply.message.tool_calls == [ToolCall("call_1", "send_otp", {"phone_number": "0771234567"})]
    ask(model, [Message("user", text="hi"), reply.message,
                Message("user", tool_results=[ToolResult("call_1", "sent", is_error=False)])])
    assert api.body["input"][1:] == [REASONING, CALL, {"type": "function_call_output", "call_id": "call_1",
                                                       "output": "sent"}]


def test_other_messages_are_rebuilt_from_neutral_fields():
    api = Api()
    ask(model_for(api), [
        Message("user", text="hi"),
        Message("assistant", text="Checking", tool_calls=[ToolCall("c1", "send_otp", {"phone_number": "1"})],
                raw=[{"type": "something_else"}], provider="anthropic"),
        Message("user", tool_results=[ToolResult("c1", "no", is_error=True)]),
    ])
    assert api.body["input"][1:] == [
        {"role": "assistant", "content": "Checking"},
        {"type": "function_call", "call_id": "c1", "name": "send_otp", "arguments": '{"phone_number": "1"}'},
        {"type": "function_call_output", "call_id": "c1", "output": "no"}]


@pytest.mark.parametrize("arguments", ["not json", "[1, 2]", ""])
def test_unreadable_arguments_become_empty(arguments):
    reply = ask(model_for(Api(output=[dict(CALL, arguments=arguments)])))
    assert reply.message.tool_calls == [ToolCall("call_1", "send_otp", {})]
    result = catalog.run(reply.message.tool_calls[0], "chat-1")
    assert result.is_error and result.content.startswith("Invalid arguments")


def test_failed_response_is_an_upstream_error():
    with pytest.raises(UpstreamError):
        ask(model_for(Api(output=[], status="failed")))


@pytest.mark.parametrize("status", [400, 429, 500])
def test_api_errors_are_hidden(status, caplog):
    with caplog.at_level(logging.ERROR), pytest.raises(UpstreamError):
        ask(model_for(Api(http_status=status)))
    assert "status=" + str(status) in caplog.text and "secret customer text" not in caplog.text
