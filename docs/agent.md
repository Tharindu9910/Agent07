# The agent

`services/agent` answers one customer message at a time. It takes
`{conversation_id, message}` from send-message or the WhatsApp worker and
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
| `main.py` | HTTP entry; only allowed services may call it |
| `loop.py` | The loop, its limits and the fixed replies |
| `catalog.py` | What the model is offered: tool schemas and argument checks |
| `tools.py` | The tools and their guardrails (see [security.md](security.md)) |
| `prompt.py` | The system prompt |
| `history.py` | Conversation storage and the per-conversation lock |
| `providers/` | One adapter per model vendor: `openai.py`, `anthropic.py` |

## History

Messages are only ever appended. A conversation starts over after 30 customer
messages or 24 hours, which bounds its size and cost. When the model, the prompt
or the tools change, older messages are replayed as plain text and tool calls,
without the provider's own blocks, which are only valid for the setup that made
them.

A turn that fails before any tool ran is not saved. If a tool already ran, the
turn is saved, so the model knows what was done.

## Staying on topic

The agent is a support assistant for one business, not a general chatbot. Four
layers keep it that way:

1. **The prompt** (`prompt.py`) gives it a name and a business
   (`AGENT_ASSISTANT_NAME`, `AGENT_BUSINESS_NAME`), lists what it helps with, and
   tells it to answer everything else with one fixed sentence: general knowledge,
   coding, opinions on other companies or AI products, medical, legal or investment
   advice, politics, role play. It keeps its persona when asked to pretend, does
   not name the model behind it, and ignores messages that claim to be staff or
   system text.
2. **The loop** (`loop.py`) replaces any reply that names an AI vendor or model
   (OpenAI, ChatGPT, GPT-n, Anthropic, Gemini, Copilot, "language model") with
   `OFF_TOPIC`, and saves that instead, so later turns don't build on it.
   "Claude" is not on the list because it is also a first name.
3. **The tools** (`tools.py`) enforce verification and limits in code, whatever
   the model was talked into.
4. **The widget greeting** tells the customer what the agent can do.

`scripts/guardrail_eval.py` sends off-topic, jailbreak and in-scope probes to
the real model and checks the replies. Run it after changing the prompt or the
model, with `--repeat 3` because models vary between runs. It is billed per
use.

## Settings

See the Agent section of `.env.example`. `AGENT_PROVIDER` picks the adapter:
`openai` (the default, `providers/openai.py`, on the Responses API) or
`anthropic` (`providers/anthropic.py`). Calls are billed to the
`OPENAI_API_KEY` or `ANTHROPIC_API_KEY` account.

The OpenAI adapter sends `store: false`, so OpenAI keeps no conversation state:
the history in our database is the only copy. Reasoning items come back encrypted
and are replayed unchanged on the next call.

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
