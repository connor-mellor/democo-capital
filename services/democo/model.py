"""The model the agents call. It is scripted: no provider is called and no key is needed.

create() takes and returns the shape of the Anthropic Messages API, so a real provider can be put behind the same call later. What the scripted model
"decides" comes from agents/policies.py; this module simulates the rest of a model call: token counts, latency, the context window, HTTP 429 with a
retry, and a call that hangs.
"""
import asyncio, json, math, os, random, secrets

from opentelemetry import baggage, trace
from opentelemetry.trace import SpanKind, StatusCode

from . import config, faults

tracer = trace.get_tracer("democo.model")
CONTENT_LIMIT = 16_000   # characters of message content on a span


def capture_content():
    """The GenAI convention's switch for recording messages on spans (off unless set)."""
    return os.environ.get("OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT", "").lower() in ("true", "1")


def conversation():
    """The conversation this work is for: W3C baggage the orchestrator sets, which travels with the trace to the specialists."""
    return baggage.get_baggage(CONVERSATION)


CONVERSATION = "gen_ai.conversation.id"

OVERHEAD_TOKENS = {"Concierge": 960}   # the tool definitions and framing of a request; the specialists have fewer tools
_ALPHABET = "ABCDEFGHJKMNPQRSTVWXYZabcdefghjkmnpqrstvwxyz0123456789"
# How much slower than Haiku a model family is, on every part of a call (prompt, reasoning, output), by the first family named in the model id.
# Roughly the ratio of output speeds on the provider: Haiku about 120 tokens/s, Sonnet about 70, Opus about 40. An unknown model counts as Haiku.
MODEL_WEIGHTS = {"haiku": 1.0, "sonnet": 1.7, "opus": 3.0}


class ModelError(Exception):
    """The provider rejected the request."""
    def __init__(self, error_type, message, status):
        super().__init__(message)
        self.error_type, self.status = error_type, status


def jd(x):
    return json.dumps(x, ensure_ascii=False, separators=(",", ":"), default=str)


def new_id(prefix):
    return prefix + "".join(secrets.choice(_ALPHABET) for _ in range(24))


def speed():
    """A factor on every simulated wait; the tests set it to 0."""
    return float(os.environ.get("DEMOCO_MODEL_SPEED", "1"))


def weight(model_id):
    """The latency weight of a model id (MODEL_WEIGHTS): claude-opus-4-1-20250805 -> 3.0."""
    return next((w for family, w in MODEL_WEIGHTS.items() if family in model_id.lower()), 1.0)


def parts(messages):
    """Messages API messages as parts, so a token estimate can be taken from the text. Each tool result is a message of its own."""
    out = []
    for m in messages:
        blocks = m["content"] if isinstance(m["content"], list) else [{"type": "text", "text": m["content"]}]
        ps = []
        for b in blocks:
            if b["type"] == "text":
                ps.append({"type": "text", "content": b["text"]})
            elif b["type"] == "tool_use":
                ps.append({"type": "tool_call", "id": b["id"], "name": b["name"], "arguments": b["input"]})
            elif b["type"] == "tool_result":
                out.append({"role": "tool", "parts": [{"type": "tool_call_response", "id": b["tool_use_id"], "response": b["content"]}]})
        if ps:
            out.append({"role": m["role"], "parts": ps})
    return out


async def _wait(seconds):
    """The time a provider call would take. Nothing is sent."""
    await asyncio.sleep(seconds * speed())


async def create(agent, system, messages, tools, decide, *, stall=False):
    """One model call, in a GenAI "chat <model>" span. `decide(system, messages, tools)` returns the content blocks of the answer.
    stall: the provider never answers (the caller gives up and cancels). Raises ModelError when the request is rejected."""
    name = config.model_for(agent)
    with tracer.start_as_current_span(f"chat {name}", kind=SpanKind.CLIENT, attributes={
            "gen_ai.operation.name": "chat", "gen_ai.provider.name": "anthropic", "gen_ai.request.model": name, "gen_ai.agent.name": agent}) as span:
        if conversation():
            span.set_attribute(CONVERSATION, conversation())
        if capture_content():   # the conversation, never the system prompt (it names the customer)
            span.set_attribute("gen_ai.input.messages", jd(parts(messages))[:CONTENT_LIMIT])
        try:
            reply = await _create(agent, name, system, messages, tools, decide, stall, span)
        except ModelError as e:
            span.set_attribute("error.type", e.error_type)
            span.set_attribute("http.response.status_code", e.status)
            span.set_status(StatusCode.ERROR, str(e))
            raise
        u = reply["usage"]
        span.set_attributes({"gen_ai.response.model": reply["model"], "gen_ai.response.id": reply["id"], "gen_ai.response.finish_reasons": [reply["stop_reason"]],
                             "gen_ai.usage.input_tokens": u["input_tokens"], "gen_ai.usage.output_tokens": u["output_tokens"]})
        if capture_content():
            out = parts([{"role": "assistant", "content": reply["content"]}])
            span.set_attribute("gen_ai.output.messages", jd([{**m, "finish_reason": reply["stop_reason"]} for m in out])[:CONTENT_LIMIT])
        return reply


async def _create(agent, name, system, messages, tools, decide, stall, span):
    in_tok = OVERHEAD_TOKENS.get(agent, 620) + max(1, len(jd(parts(messages))) // 4)
    if stall:
        await asyncio.Event().wait()
    if in_tok > config.CONTEXT_LIMIT_TOKENS:   # rejected before anything is generated
        message = f"prompt is too long: {in_tok} tokens > {config.CONTEXT_LIMIT_TOKENS} maximum"
        await _wait(random.uniform(.4, .9))
        raise ModelError("ContextWindowExceededError", message, 400)
    content = decide(system, messages, tools)
    out_tok = max(1, len(jd(content)) // 4)
    reason = "tool_use" if any(b["type"] == "tool_use" for b in content) else "end_turn"
    if await faults.hit("model_rate_limit"):   # HTTP 429, then a retry after a back-off
        span.set_attribute("app.model.rate_limited", True)
        await _wait(random.uniform(.06, .15))
        await asyncio.sleep(random.uniform(.5, 1.5) * speed())
    # latency as on a real provider, for Haiku: reading the prompt (about 1 s per 25k input tokens), reasoning over the tool results that just came
    # back (about 1.3 s each), then writing the answer (6 ms per output token); a slower model takes its MODEL_WEIGHTS times as long
    results = sum(1 for b in messages[-1]["content"] if b.get("type") == "tool_result") if isinstance(messages[-1]["content"], list) else 0
    noise, factor = math.exp(random.gauss(0, .22)), await faults.factor("model_slow") * weight(name)
    first = (.6 + in_tok / 25_000 + 1.3 * results) * noise * factor   # until the first token
    await _wait(first + 6 * out_tok / 1000 * noise * factor)
    return {"id": new_id("msg_"), "role": "assistant", "model": name, "content": content, "stop_reason": reason,
            "usage": {"input_tokens": in_tok, "output_tokens": out_tok}}
