"""The custom spans of T08: an agent run (invoke_agent, chat, execute_tool, GenAI attributes) and the database spans."""
import asyncio

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode

from democo import config, db, faults, model
from democo.agents import loop, policies

SYSTEM = "You are TestAgent. The verified customer is Ada Example."


@pytest.fixture
def spans(monkeypatch):
    """The tracers come from a provider of their own, so the process-wide provider (off in tests) is untouched."""
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    for mod in (model, loop, db):
        monkeypatch.setattr(mod, "tracer", provider.get_tracer("test"))
    monkeypatch.setenv("DEMOCO_MODEL_SPEED", "0")
    monkeypatch.delenv("OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT", raising=False)

    async def no_faults(name):
        return None
    monkeypatch.setattr(faults, "get", no_faults)
    return exporter


def decide(system, messages, tools):
    """One tool call, then an answer."""
    last = messages[-1]["content"]
    if isinstance(last, list) and last[0].get("type") == "tool_result":
        return [{"type": "text", "text": "Here are your holdings."}]
    return [{"type": "tool_use", "id": "toolu_1", "name": "lookup", "input": {"q": "holdings"}}]


def agent(monkeypatch, execute):
    monkeypatch.setitem(policies.POLICY, "TestAgent", decide)
    return loop.Agent(name="TestAgent", system=SYSTEM, tools=[], execute=execute)


async def ok_tool(name, args):
    return loop.ToolResult("3 holdings")


def by_name(exporter):
    return {s.name: s for s in exporter.get_finished_spans()}


def test_an_agent_run_has_genai_spans(spans, monkeypatch):
    res = asyncio.run(loop.run(agent(monkeypatch, ok_tool), [{"role": "user", "content": "show my holdings"}], attrs={"gen_ai.conversation.id": "c1"}))
    assert res.outcome == "ok"
    s = spans.get_finished_spans()
    run = next(x for x in s if x.name == "invoke_agent TestAgent")
    chats = [x for x in s if x.name == f"chat {config.model_for('TestAgent')}"]
    tool = next(x for x in s if x.name == "execute_tool lookup")
    assert run.attributes["gen_ai.operation.name"] == "invoke_agent" and run.attributes["gen_ai.agent.name"] == "TestAgent"
    assert run.attributes["gen_ai.conversation.id"] == "c1" and run.attributes["app.chat.outcome"] == "ok" and run.attributes["app.agent.tool_calls"] == 1
    assert len(chats) == 2 and all(c.parent.span_id == run.context.span_id for c in chats)
    assert tool.parent.span_id == run.context.span_id and tool.attributes["gen_ai.tool.name"] == "lookup" and tool.attributes["gen_ai.tool.call.id"] == "toolu_1"
    first, second = sorted(chats, key=lambda c: c.start_time)
    assert first.attributes["gen_ai.response.finish_reasons"] == ("tool_use",) and second.attributes["gen_ai.response.finish_reasons"] == ("end_turn",)
    assert all(c.attributes["gen_ai.usage.input_tokens"] > 0 and c.attributes["gen_ai.usage.output_tokens"] > 0 for c in chats)
    assert all("gen_ai.input.messages" not in c.attributes for c in chats)   # off unless switched on


def test_message_content_only_when_switched_on_and_never_the_system_prompt(spans, monkeypatch):
    monkeypatch.setenv("OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT", "true")
    asyncio.run(loop.run(agent(monkeypatch, ok_tool), [{"role": "user", "content": "show my holdings"}]))
    chats = sorted((x for x in spans.get_finished_spans() if x.name.startswith("chat ")), key=lambda c: c.start_time)
    assert "show my holdings" in chats[0].attributes["gen_ai.input.messages"]
    assert "Here are your holdings." in chats[1].attributes["gen_ai.output.messages"]
    assert all("Ada Example" not in str(c.attributes) for c in chats)


def test_a_failing_tool_is_an_error_span(spans, monkeypatch):
    async def broken(name, args):
        raise TimeoutError("no answer within 8 s")
    res = asyncio.run(loop.run(agent(monkeypatch, broken), [{"role": "user", "content": "show my holdings"}]))
    tool = by_name(spans)["execute_tool lookup"]
    assert tool.attributes["error.type"] == "TimeoutError" and tool.status.status_code == StatusCode.ERROR
    assert by_name(spans)["invoke_agent TestAgent"].attributes["app.chat.outcome"] == res.outcome == "error"


def test_a_context_overflow_marks_the_model_call_and_the_run(spans, monkeypatch):
    monkeypatch.setattr(config, "CONTEXT_LIMIT_TOKENS", 1)
    res = asyncio.run(loop.run(agent(monkeypatch, ok_tool), [{"role": "user", "content": "show my holdings"}]))
    chat = by_name(spans)[f"chat {config.model_for('TestAgent')}"]
    run = by_name(spans)["invoke_agent TestAgent"]
    assert chat.attributes["error.type"] == "ContextWindowExceededError" and chat.status.status_code == StatusCode.ERROR
    assert run.attributes["app.chat.outcome"] == res.outcome == "context_overflow" and run.status.status_code == StatusCode.ERROR


def test_database_spans_skip_housekeeping_and_carry_no_values(spans, monkeypatch):
    async def fake_exec(sql, args, how, delay_s, latency_s):
        return {"ok": 1}
    monkeypatch.setattr(db, "_exec", fake_exec)
    asyncio.run(db.fetchrow("SELECT * FROM trades WHERE id = %s", "TRD-1", attrs={"app.trade_id": "TRD-1"}))
    asyncio.run(db.fetchrow("SELECT value FROM settings WHERE key = %s", "loadgen", quiet=True))
    [s] = spans.get_finished_spans()
    assert s.name == "SELECT" and s.attributes["db.system.name"] == "postgresql" and s.attributes["db.operation.name"] == "SELECT"
    assert s.attributes["db.query.text"] == "SELECT * FROM trades WHERE id = %s" and s.attributes["app.trade_id"] == "TRD-1"
    assert "TRD-1" not in s.attributes["db.query.text"]


def test_the_conversation_id_from_baggage_is_on_every_genai_span(spans, monkeypatch):
    """The orchestrator puts the conversation in W3C baggage; a specialist's run, model calls and tool calls all carry it (AI Ecosystem groups by it)."""
    from opentelemetry import baggage, context

    async def specialist_run():
        token = context.attach(baggage.set_baggage("gen_ai.conversation.id", "conv-42"))
        try:
            return await loop.run(agent(monkeypatch, ok_tool), [{"role": "user", "content": "show my holdings"}])
        finally:
            context.detach(token)
    asyncio.run(specialist_run())
    s = spans.get_finished_spans()
    assert len(s) == 4 and all(x.attributes["gen_ai.conversation.id"] == "conv-42" for x in s)   # invoke_agent, 2 chat, execute_tool
