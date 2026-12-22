"""A message published inside a trace is handled in the same trace, and a retry keeps its traceparent."""
import asyncio

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import SpanKind

from democo import queue


@pytest.fixture
def spans(monkeypatch):
    """queue's tracer comes from a provider of its own, so the process-wide provider (off in tests) is untouched."""
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(queue, "tracer", provider.get_tracer("test"))
    return exporter


@pytest.fixture
def table(monkeypatch):
    """queue_messages in memory: the row publish() inserts, and the UPDATE a retry makes."""
    rows, updates = {}, []

    async def fetchrow(sql, *args, **kw):
        q, kind, _payload, traceparent, ticket_id, customer_id, summary, *_ = args
        mid = len(rows) + 1
        rows[mid] = {"id": mid, "queue": q, "kind": kind, "payload": {}, "traceparent": traceparent, "ticket_id": ticket_id,
                     "customer_id": customer_id, "attempt": 1, "replay": False, "wait_ms": 3.0}
        return {"id": mid}

    async def execute(sql, *args, **kw):
        updates.append((sql, args))

    monkeypatch.setattr(queue.db, "fetchrow", fetchrow)
    monkeypatch.setattr(queue.db, "execute", execute)
    return rows, updates


def test_the_handler_runs_in_the_publishers_trace(spans, table):
    rows, _ = table
    tracer = queue.tracer

    async def go():
        with tracer.start_as_current_span("POST /v1/trades") as request:
            mid = await queue.publish("orders", "order", {"trade_id": "TRD-1"}, attrs={"ticket.parent_id": "TKT-1"})
        handled = []

        async def handle(m):
            handled.append(m["id"])
            return "completed"
        await queue._one("orders", handle, rows[mid], (1, 2))
        return request, mid, handled

    request, mid, handled = asyncio.run(go())
    assert handled == [mid]
    assert rows[mid]["traceparent"].split("-")[1] == format(request.get_span_context().trace_id, "032x")
    by_name = {s.name: s for s in spans.get_finished_spans()}
    send, process = by_name["send orders"], by_name["process orders"]
    assert send.kind == SpanKind.PRODUCER and send.parent.span_id == request.get_span_context().span_id
    assert send.attributes["ticket.parent_id"] == "TKT-1" and send.attributes["messaging.message.id"] == str(mid)
    assert process.kind == SpanKind.CONSUMER
    assert process.context.trace_id == request.get_span_context().trace_id
    assert process.parent.span_id == send.context.span_id
    assert process.attributes["messaging.destination.name"] == "orders"
    assert process.attributes["app.queue.attempt"] == 1 and process.attributes["app.queue.outcome"] == "completed"


def test_a_retry_keeps_the_traceparent_and_marks_the_span(spans, table):
    rows, updates = table

    async def go():
        with queue.tracer.start_as_current_span("POST /v1/transfers"):
            mid = await queue.publish("transfers.outbound", "transfer", {"transfer_id": "TRF-1"})

        async def handle(m):
            raise queue.Retry("bank answered 503", "BankUnavailableError")
        await queue._one("transfers.outbound", handle, rows[mid], (1, 2))
        return mid

    mid = asyncio.run(go())
    retry_sql, retry_args = updates[-1]
    assert "state = 'retry'" in retry_sql and rows[mid]["traceparent"] in retry_args
    process = next(s for s in spans.get_finished_spans() if s.name == "process transfers.outbound")
    assert process.attributes["app.queue.outcome"] == "retry"
    assert process.attributes["error.type"] == "BankUnavailableError"
    assert not process.status.is_ok


def test_without_tracing_the_traceparent_stays_null(table):
    rows, _ = table   # no spans fixture: the process-wide provider is the no-op one
    mid = asyncio.run(queue.publish("notifications", "order.confirmed", {"customer_id": "CUS-1", "text": "hi"}))
    assert rows[mid]["traceparent"] is None
