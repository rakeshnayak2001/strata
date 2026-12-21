"""Optional Langfuse export. Keep raw questions and passage text local."""

from __future__ import annotations

import base64
from functools import lru_cache
from typing import Any

from opentelemetry import trace
from opentelemetry.context import Context
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from strata.config import get_settings


@lru_cache
def exporter() -> trace.Tracer | None:
    settings = get_settings()
    if not settings.langfuse_public_key or not settings.langfuse_secret_key:
        return None
    credentials = (
        f"{settings.langfuse_public_key}:{settings.langfuse_secret_key.get_secret_value()}"
    )
    encoded = base64.b64encode(credentials.encode()).decode()
    provider = TracerProvider(resource=Resource.create({"service.name": "strata"}))
    provider.add_span_processor(
        BatchSpanProcessor(
            OTLPSpanExporter(
                endpoint=settings.langfuse_base_url.rstrip("/") + "/api/public/otel/v1/traces",
                headers={"Authorization": f"Basic {encoded}"},
                timeout=5,
            )
        )
    )
    return provider.get_tracer("strata")


def export_trace(started: float, spans: list[dict[str, Any]]) -> None:
    tracer = exporter()
    if tracer is None:
        return
    active: dict[str, trace.Span] = {}
    ends: dict[str, int] = {}
    for span in spans:
        parent = active.get(span.get("parent", "")) or active.get("root")
        start = int(started * 1e9) + int(span["start_ms"] * 1e6)
        attributes = {
            k: v for k, v in span.get("attrs", {}).items() if isinstance(v, (int, float, bool))
        }
        current = tracer.start_span(
            span["name"],
            context=trace.set_span_in_context(parent) if parent else Context(),
            start_time=start,
            attributes=attributes,
        )
        if span["status"] == "error":
            current.set_status(trace.StatusCode.ERROR)
        active[span["id"]] = current
        ends[span["id"]] = start + int(span["duration_ms"] * 1e6)
    for key in reversed(active):
        active[key].end(end_time=ends[key])
