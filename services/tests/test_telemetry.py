"""Tracing is off in tests and plain local runs, on in the cluster, and a dead endpoint never stops a process."""
import os, pathlib, subprocess, sys

from democo import telemetry

SERVICES = pathlib.Path(__file__).resolve().parents[1]


def test_off_with_democo_local_and_nothing_is_set_up(monkeypatch):
    monkeypatch.setenv("DEMOCO_LOCAL", "1")
    monkeypatch.delenv("DEMOCO_EXPORT", raising=False)
    assert not telemetry.enabled()
    assert telemetry.setup() is None
    from opentelemetry import trace
    assert type(trace.get_tracer_provider()).__module__.startswith("opentelemetry.trace")   # the API's no-op proxy, not the SDK


def test_democo_export_or_no_democo_local_turns_it_on(monkeypatch):
    monkeypatch.setenv("DEMOCO_LOCAL", "1")
    monkeypatch.setenv("DEMOCO_EXPORT", "1")
    assert telemetry.enabled()
    monkeypatch.delenv("DEMOCO_LOCAL")
    monkeypatch.delenv("DEMOCO_EXPORT")
    assert telemetry.enabled()


def test_on_it_sets_up_the_sdk_and_httpx_and_survives_a_dead_endpoint():
    # in a child process: setup() changes process-wide state (the global provider, the httpx classes)
    code = """
from opentelemetry import trace
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
from democo import telemetry
p = telemetry.setup()
assert p is not None and trace.get_tracer_provider() is p
assert p.resource.attributes["service.name"] == "order-router"
assert p.resource.attributes["k8s.pod.name"] == "order-router-abc"
assert HTTPXClientInstrumentor().is_instrumented_by_opentelemetry
with trace.get_tracer("test").start_as_current_span("one"):
    pass
p.shutdown()   # exports to a port nobody listens on: logged, not raised
print("ok")
"""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("OTEL_", "DEMOCO_"))}
    env.update(SERVICE_NAME="order-router", OTEL_RESOURCE_ATTRIBUTES="k8s.pod.name=order-router-abc",
               OTEL_EXPORTER_OTLP_ENDPOINT="http://127.0.0.1:9", OTEL_EXPORTER_OTLP_TIMEOUT="1")
    done = subprocess.run([sys.executable, "-c", code], cwd=SERVICES, env=env, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0 and done.stdout.strip().endswith("ok"), done.stdout + done.stderr
