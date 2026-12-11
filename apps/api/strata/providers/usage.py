"""Per-request accounting of every model call.

Providers report each call to `record_call`. A `UsageLedger` bound to the
current asyncio context (via `usage_scope()`) collects them, so the agent,
tracing and eval code can read tokens/cost/latency for one request without
threading a ledger through every function signature.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Literal

from strata.providers.pricing import cost_usd
from strata.providers.types import Usage

logger = logging.getLogger("strata.usage")

CallKind = Literal["completion", "stream", "structured", "embedding"]


@dataclass(frozen=True, slots=True)
class CallRecord:
    provider: str
    model: str
    kind: CallKind
    usage: Usage
    latency_ms: float
    cost_usd: float
    label: str | None = None  # e.g. the agent node that made the call
    ended_at: float = field(default_factory=time.time)  # wall clock, for trace waterfalls


@dataclass(slots=True)
class UsageLedger:
    calls: list[CallRecord] = field(default_factory=list)

    @property
    def usage(self) -> Usage:
        total = Usage()
        for call in self.calls:
            total = total + call.usage
        return total

    @property
    def cost_usd(self) -> float:
        return sum(c.cost_usd for c in self.calls)


# A stack, so scopes nest: a request-level ledger and a per-agent-node ledger
# both see the same call.
_ledgers: ContextVar[tuple[UsageLedger, ...]] = ContextVar("strata_usage_ledgers", default=())
_label: ContextVar[str | None] = ContextVar("strata_usage_label", default=None)


@contextmanager
def usage_scope() -> Iterator[UsageLedger]:
    """Collect every model call made inside the block (including nested scopes)."""
    ledger = UsageLedger()
    token = _ledgers.set((*_ledgers.get(), ledger))
    try:
        yield ledger
    finally:
        _ledgers.reset(token)


@contextmanager
def usage_label(label: str) -> Iterator[None]:
    """Tag calls made inside the block (e.g. with the agent node name)."""
    token = _label.set(label)
    try:
        yield
    finally:
        _label.reset(token)


def record_call(
    *, provider: str, model: str, kind: CallKind, usage: Usage, latency_ms: float
) -> CallRecord:
    record = CallRecord(
        provider=provider,
        model=model,
        kind=kind,
        usage=usage,
        latency_ms=latency_ms,
        cost_usd=cost_usd(model, usage),
        label=_label.get(),
    )
    logger.info(
        "llm_call provider=%s model=%s kind=%s in=%d out=%d cost=$%.6f latency=%.0fms label=%s",
        provider,
        model,
        kind,
        usage.input_tokens,
        usage.output_tokens,
        record.cost_usd,
        latency_ms,
        record.label,
    )
    for ledger in _ledgers.get():
        ledger.calls.append(record)
    return record
