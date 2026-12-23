"""Request traces: what ran, in what order, for how long, at what cost.

A trace is one row per request in `traces`, holding a flat list of spans:

    request                         the whole run (question, route, outcome)
    ├─ node:router                  one span per agent node (from node_start/node_end)
    │  └─ llm:gemini-2.5-flash      one span per model call, from the usage ledger
    ├─ node:retriever
    │  ├─ retrieval:embed           per-stage timings reported by the retriever
    │  ├─ retrieval:vector / bm25 / fuse / rerank
    ...

A spoken question adds `voice:stt`, `voice:spoken_version`, `voice:first_audio`
and `voice:tts` spans to the same trace, which then starts when the user stops
talking.

Spans are positioned by `start_ms` (offset from the request start), so the
UI can draw a waterfall. The retrieved chunk ids are stored on the request
span, which is what you need to debug a bad answer ("was the right passage
even retrieved?").

Model calls carry only their end time and latency, so their start is derived
(`end - latency`). Retrieval stages run concurrently inside the retriever,
so they are laid out from the start of their node in pipeline order (embed
and BM25 together, then fuse, then rerank) using their measured durations.
"""

from __future__ import annotations

import logging
import time
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from strata.db.models import Trace
from strata.providers.usage import UsageLedger

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class TraceBuilder:
    name: str
    started: float = field(default_factory=time.time)  # wall clock (seconds)
    spans: list[dict[str, Any]] = field(default_factory=list)
    _open: dict[str, float] = field(default_factory=dict)

    def _offset_ms(self, ts: float) -> float:
        return round((ts - self.started) * 1000, 1)

    def on_event(self, event: dict[str, Any]) -> None:
        """Feed every agent event; node start/end pairs become spans."""
        kind = event.get("type")
        if kind == "node_start":
            self._open[event["node"]] = float(event.get("ts", time.time()))
        elif kind in ("node_end", "node_error"):
            node = event["node"]
            began = self._open.pop(node, time.time())
            duration = event.get("duration_ms", round((time.time() - began) * 1000, 1))
            span: dict[str, Any] = {
                "id": uuid.uuid4().hex[:12],
                "name": f"node:{node}",
                "kind": "node",
                "start_ms": self._offset_ms(began),
                "duration_ms": duration,
                "status": "error" if kind == "node_error" else "ok",
                "attrs": {
                    k: event[k]
                    for k in ("input_tokens", "output_tokens", "cost_usd", "error")
                    if k in event
                },
            }
            output = event.get("output") or {}
            if output:
                span["attrs"]["output"] = {k: v for k, v in output.items() if k != "context"}
            self.spans.append(span)
            for timing in output.get("retrieval_timings", []):
                self._retrieval_spans(span, timing)

    def _retrieval_spans(self, parent: dict[str, Any], timing: dict[str, Any]) -> None:
        start = parent["start_ms"]
        first_stage = max(timing.get("embed", 0) + timing.get("vector", 0), timing.get("bm25", 0))
        layout = [
            ("embed", start),
            ("vector", start + timing.get("embed", 0)),
            ("bm25", start),
            ("fuse", start + first_stage),
            ("rerank", start + first_stage + timing.get("fuse", 0)),
        ]
        for stage, offset in layout:
            if stage in timing:
                self.spans.append(
                    {
                        "id": uuid.uuid4().hex[:12],
                        "parent": parent["id"],
                        "name": f"retrieval:{stage}",
                        "kind": "retrieval",
                        "start_ms": round(offset, 1),
                        "duration_ms": timing[stage],
                        "status": "ok",
                        "attrs": {"query": timing.get("query"), "mode": timing.get("mode")},
                    }
                )

    def add_model_calls(self, ledger: UsageLedger) -> None:
        nodes = [s for s in self.spans if s["kind"] == "node"]
        for call in ledger.calls:
            end = self._offset_ms(call.ended_at)
            parent = next(
                (
                    s
                    for s in reversed(nodes)
                    if s["name"] == f"node:{call.label}" and s["start_ms"] <= end
                ),
                None,
            )
            self.spans.append(
                {
                    "id": uuid.uuid4().hex[:12],
                    "parent": parent["id"] if parent else None,
                    "name": f"{call.kind}:{call.model}",
                    "kind": "embedding" if call.kind == "embedding" else "llm",
                    "start_ms": self._offset_ms(call.ended_at - call.latency_ms / 1000),
                    "duration_ms": round(call.latency_ms, 1),
                    "status": "ok",
                    "attrs": {
                        "provider": call.provider,
                        "input_tokens": call.usage.input_tokens,
                        "output_tokens": call.usage.output_tokens,
                        "cost_usd": round(call.cost_usd, 6),
                        "label": call.label,
                    },
                }
            )

    def add_span(self, name: str, kind: str, duration_ms: float, **attrs: Any) -> None:
        now = time.time()
        self.spans.append(
            {
                "id": uuid.uuid4().hex[:12],
                "name": name,
                "kind": kind,
                "start_ms": self._offset_ms(now - duration_ms / 1000),
                "duration_ms": round(duration_ms, 1),
                "status": "ok",
                "attrs": attrs,
            }
        )

    def finish(self, status: str, **attrs: Any) -> list[dict[str, Any]]:
        root = {
            "id": "root",
            "name": "request",
            "kind": "request",
            "start_ms": 0.0,
            "duration_ms": self._offset_ms(time.time()),
            "status": status,
            "attrs": attrs,
        }
        for span in self.spans:
            span["parent"] = span.get("parent") or "root"
        return [root, *sorted(self.spans, key=lambda s: s["start_ms"])]


async def extend_trace(
    sessionmaker: async_sessionmaker[AsyncSession],
    trace_id: uuid.UUID,
    builder: TraceBuilder,
    *,
    since: int,
    cost_usd: float = 0.0,
    attrs: dict[str, Any] | None = None,
) -> None:
    """Add the spans recorded after a trace was stored (everything from index
    `since`), and stretch the request to cover them. Voice needs this: the answer
    is stored before it is spoken."""
    try:
        async with sessionmaker() as session:
            row = await session.get(Trace, trace_id, with_for_update=True)
            if row is None:
                return
            root, *spans = row.spans
            added = [{**s, "parent": s.get("parent") or "root"} for s in builder.spans[since:]]
            duration = builder._offset_ms(time.time())
            root = {
                **root,
                "duration_ms": duration,
                "attrs": {**root.get("attrs", {}), **(attrs or {})},
            }
            row.spans = [root, *sorted([*spans, *added], key=lambda s: s["start_ms"])]
            row.duration_ms = duration
            row.cost_usd = round(row.cost_usd + cost_usd, 6)
            await session.commit()
    except Exception:
        logger.exception("failed to extend trace")


async def save_trace(
    sessionmaker: async_sessionmaker[AsyncSession],
    builder: TraceBuilder,
    spans: list[dict[str, Any]],
    *,
    user_id: uuid.UUID,
    query_id: uuid.UUID | None,
    ledger: UsageLedger,
    status: str,
) -> uuid.UUID | None:
    """Store a trace. Tracing must never break a request, so failures are logged."""
    try:
        async with sessionmaker() as session:
            row = Trace(
                user_id=user_id,
                query_id=query_id,
                name=builder.name,
                status=status,
                started_at=datetime.fromtimestamp(builder.started, UTC),
                duration_ms=spans[0]["duration_ms"],
                spans=spans,
                input_tokens=ledger.usage.input_tokens,
                output_tokens=ledger.usage.output_tokens,
                cost_usd=round(ledger.cost_usd, 6),
            )
            session.add(row)
            await session.commit()
            try:
                from strata.observability.export import export_trace

                export_trace(builder.started, spans)
            except Exception:
                logger.exception("Langfuse export failed")
            return row.id
    except Exception:
        logger.exception("failed to store trace")
        return None
