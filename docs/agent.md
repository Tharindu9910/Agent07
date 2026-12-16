# The agent

`services/agent` answers one customer message at a time. It takes
`{conversation_id, message}` from send-message or the WhatsApp middleware and
returns `{response}`.

```
lock the conversation
load its history
repeat, at most 6 times:
    ask the model
    if it asks for tools: check the arguments, run them, send back every result
    otherwise: that is the answer
save the new messages and token counts
unlock
```

The loop is written out in `loop.py` rather than left to an SDK helper, so that a
tool call can later be held for a person's approval before it runs.

## Files

| File | Contents |
| --- | --- |
| `main.py` | HTTP entry; only allowed service accounts may call it |
| `loop.py` | The loop, its limits and the fixed replies |
| `catalog.py` | What the model is offered: tool schemas and argument checks |
| `tools.py` | The tools and their guardrails (see [security.md](security.md)) |
| `prompt.py` | The system prompt |
| `history.py` | Conversation storage and the per-conversation lock |
| `providers/` | One adapter per model vendor |

## History

Messages are only ever appended. A conversation starts over after 30 customer
messages or 24 hours, which bounds its size and cost. When the model, the prompt
or the tools change, older messages are replayed as plain text and tool calls,
without the provider's own blocks, which are only valid for the setup that made
them.

A turn that fails before any tool ran is not saved. If a tool already ran, the
turn is saved, so the model knows what was done.

## Settings

See the Agent section of `.env.example`. Claude calls are billed to the
`ANTHROPIC_API_KEY` account; a claude.ai subscription does not cover them.

## Adding a provider

1. Add `providers/<name>.py` with a class that has a `name` (provider and model)
   and `complete(system, tools, messages, timeout)`, returning a `ModelReply`.
   The shapes are in `providers/base.py`.
2. Turn `Message` objects into the vendor's request. Replay `raw` only when
   `message.provider` is your own.
3. Map its stop reasons to `end`, `tool_use`, `max_tokens` or `refusal`, and its
   errors to `UpstreamError` without logging response bodies.
4. Register the name in `providers/__init__.py`.

The loop, tools, history and tests in `tests/test_agent.py` do not change.
