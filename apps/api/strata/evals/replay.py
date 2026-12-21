"""Paired uncached and warm-cache requests against a dedicated eval collection."""

from __future__ import annotations

from typing import Any

from strata.agent.service import AgentService
from strata.cache.semantic import invalidate_collection
from strata.db.models import Collection
from strata.evals.dataset import GoldenSet
from strata.evals.metrics import mean, percentile
from strata.evals.runner import EVAL_USER_ID


async def replay(
    service: AgentService, collection: Collection, golden: GoldenSet
) -> dict[str, Any]:
    if collection.user_id != EVAL_USER_ID or service.cache is None:
        raise ValueError("Replay requires an eval collection and an enabled cache")
    async with service.sessionmaker() as session:
        await invalidate_collection(session, collection.id)
        await session.commit()
        collection = await session.get_one(Collection, collection.id)
    rows: dict[str, Any] = {}
    for mode in ("off", "cold", "warm"):
        answers = []
        for case in golden.cases:
            answer = await service.ask(
                collection,
                case.question,
                user_id=EVAL_USER_ID,
                persist=False,
                replay_cache=mode != "off",
            )
            if answer.degraded:
                raise RuntimeError("Degraded retrieval during replay")
            answers.append(answer)
        latencies = [a.latency_ms for a in answers]
        rows[mode] = {
            "requests": len(answers),
            "hit_rate": mean(float(a.cache_hit) for a in answers),
            "p50_ms": percentile(latencies, 50),
            "p95_ms": percentile(latencies, 95),
            "usd_per_query": mean(a.cost_usd for a in answers),
        }
    return rows
