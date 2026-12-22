"""Tracing for every process: a tracer provider that exports over OTLP/HTTP, and the httpx calls between services traced.

The server spans come from FastAPI's own telemetry (see app.create_app); this module gives them somewhere to go and carries the
trace on to the next service. Export is off with DEMOCO_LOCAL=1 (tests, scripts/run-local.sh) unless DEMOCO_EXPORT=1.
Everything else is the standard OTEL_* environment: OTEL_EXPORTER_OTLP_ENDPOINT (in the cluster, the collector, which holds the
Honeycomb key; OTEL_EXPORTER_OTLP_HEADERS for sending straight to Honeycomb) and OTEL_RESOURCE_ATTRIBUTES (namespace, deployment, pod). A dead endpoint is logged, never raised.
"""
import os

from . import config

_provider = None


def enabled():
    return os.environ.get("DEMOCO_LOCAL") != "1" or os.environ.get("DEMOCO_EXPORT") == "1"


def setup():
    """Call once at process start, before the app or the load generator's client is built. Returns the provider, or None when off."""
    global _provider
    if _provider is not None or not enabled():
        return _provider
    from opentelemetry import trace
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    # Resource.create also reads OTEL_RESOURCE_ATTRIBUTES; these keys win over it
    resource = Resource.create({"service.name": config.service_name(), "service.version": config.VERSION,
                                "deployment.environment.name": config.environment()})
    _provider = TracerProvider(resource=resource)
    _provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    trace.set_tracer_provider(_provider)
    HTTPXClientInstrumentor().instrument()   # every httpx client made from now on: a client span and a traceparent header
    return _provider
