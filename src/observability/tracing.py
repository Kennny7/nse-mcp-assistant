"""OpenTelemetry tracing initialization with safe no-op fallback."""

from __future__ import annotations

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from src.config import Settings
from src.observability.logging import get_logger

logger = get_logger(__name__)
_INITIALIZED = False


def init_tracing(settings: Settings) -> None:
    """Configure OTel TracerProvider exporting via OTLP gRPC to Tempo/Jaeger."""
    global _INITIALIZED
    if _INITIALIZED or not settings.otel_enabled:
        return
    try:
        resource = Resource.create(
            {
                "service.name": settings.otel_service_name,
                "deployment.environment": settings.app_env,
            }
        )
        provider = TracerProvider(resource=resource)
        exporter = OTLPSpanExporter(
            endpoint=settings.otel_exporter_otlp_endpoint,
            insecure=settings.otel_exporter_otlp_insecure,
        )
        provider.add_span_processor(BatchSpanProcessor(exporter))
        trace.set_tracer_provider(provider)
        HTTPXClientInstrumentor().instrument()
        _INITIALIZED = True
        logger.info(
            "otel_initialized",
            service=settings.otel_service_name,
            endpoint=settings.otel_exporter_otlp_endpoint,
        )
    except Exception as exc:  # pragma: no cover - telemetry must never block startup
        logger.warning("otel_init_failed", error=str(exc))


def instrument_fastapi_app(app: object, settings: Settings) -> None:
    """Attach FastAPI OTel instrumentation if tracing is enabled."""
    if not settings.otel_enabled:
        return
    try:
        FastAPIInstrumentor.instrument_app(app)  # type: ignore[arg-type]
    except Exception as exc:  # pragma: no cover
        logger.warning("otel_fastapi_instrument_failed", error=str(exc))


def get_tracer(name: str) -> trace.Tracer:
    """Return a named OpenTelemetry tracer."""
    return trace.get_tracer(name)
