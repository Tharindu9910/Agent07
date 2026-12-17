"""The agent loop: ask the model, run the tools it asks for, repeat until it answers.

Provider-neutral. The loop is written out, not delegated to an SDK helper, so
that a tool call can later be held for approval before it runs.
"""
import hashlib
import json
import re
import time
from dataclasses import asdict

import catalog
import history
from common.logs import get_logger, mask
from prompt import SYSTEM
from providers.base import ChatModel, Message, ToolCall, ToolResult, Usage

log = get_logger("agent")

MAX_STEPS = 6  # model calls per customer message
DEADLINE_SECONDS = 45  # send-message waits 60
MAX_CALL_SECONDS = 30
MIN_CALL_SECONDS = 5

UNFINISHED = "I couldn't finish that. Please try again or ask for a staff member."
DECLINED = "I can't help with that. Please contact a staff member."
TOO_LONG = "That answer got too long. Please ask for one thing at a time."
OFF_TOPIC = "I can only help with your account and cards. Is there something I can do for you there?"

# A support reply has no reason to name AI vendors or models. One that does has
# drifted off topic or out of character, whatever the prompt said, so the customer
# gets OFF_TOPIC instead. "Claude" is left out: it is also a customer's first name.
OFF_BRAND = re.compile(r"\b(open ?ai|chat ?gpt|gpt-?\d|anthropic|gemini|copilot|(large )?language model)s?\b", re.I)


def fingerprint(model: ChatModel) -> str:
    """Changes when the model, system prompt or tools do."""
    parts = [model.name, SYSTEM, [asdict(spec) for spec in catalog.SPECS]]
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()[:16]


def _run_tool(call: ToolCall, conversation_id: str) -> ToolResult:
    try:
        return catalog.run(call, conversation_id)
    except Exception:
        # Every call needs a result, or the saved history is unusable.
        log.exception("Tool %s crashed", call.name if call.name in catalog.TOOLS else "unknown")
        return ToolResult(call.id, "The tool failed. Its effect is unknown.", is_error=True)


def run_turn(conversation_id: str, text: str, model: ChatModel) -> str:
    """Answer one customer message and return the reply text."""
    version = fingerprint(model)
    with history.locked(conversation_id):
        conversation = history.load(conversation_id, version)
        turn = [Message("user", text=text)]
        usage = Usage()
        used_tools: list[str] = []
        steps = 0
        answer = None
        started = time.monotonic()
        try:
            while answer is None:
                remaining = DEADLINE_SECONDS - (time.monotonic() - started)
                if steps == MAX_STEPS or remaining < MIN_CALL_SECONDS:
                    answer = UNFINISHED
                    turn.append(Message("assistant", text=answer))
                    break

                reply = model.complete(SYSTEM, catalog.SPECS, conversation.messages + turn,
                                       timeout=min(MAX_CALL_SECONDS, remaining))
                steps += 1
                for name, value in asdict(reply.usage).items():
                    setattr(usage, name, getattr(usage, name) + value)

                if reply.stop in ("refusal", "max_tokens"):
                    # The reply may be cut off mid tool call, so keep our own text instead.
                    answer = DECLINED if reply.stop == "refusal" else TOO_LONG
                    turn.append(Message("assistant", text=answer))
                elif reply.message.tool_calls:
                    turn.append(reply.message)
                    results = [_run_tool(call, conversation_id) for call in reply.message.tool_calls]
                    turn.append(Message("user", tool_results=results))
                    used_tools += [c.name if c.name in catalog.TOOLS else "unknown" for c in reply.message.tool_calls]
                elif reply.message.text and OFF_BRAND.search(reply.message.text):
                    # Saved as our text, so later turns do not build on the off-brand reply.
                    log.warning("Replaced an off-brand reply conversation=%s", mask(conversation_id))
                    answer = OFF_TOPIC
                    turn.append(Message("assistant", text=answer))
                elif reply.message.text:
                    answer = reply.message.text
                    turn.append(reply.message)
                else:
                    answer = UNFINISHED
                    turn.append(Message("assistant", text=answer))
        finally:
            # Keep a failed turn only if tools ran: the model must know what was done.
            if answer is not None or used_tools:
                history.save(conversation, turn, version, usage)
            log.info("turn conversation=%s ok=%s steps=%d tools=%s input=%d output=%d cache_read=%d "
                     "cache_write=%d ms=%d", mask(conversation_id), answer is not None, steps,
                     ",".join(used_tools) or "-", usage.input_tokens, usage.output_tokens,
                     usage.cache_read_tokens, usage.cache_write_tokens, (time.monotonic() - started) * 1000)
        return answer
