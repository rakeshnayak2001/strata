"""Run the agent for one request: load memory, stream the graph, persist the
query, update memory. Shared by the HTTP endpoint, the MCP `ask` tool and
the eval harness, so all three measure exactly the same thing."""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import AsyncIterator
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from strata.agent import prompts
from strata.agent.graph import AgentState, RAGAgent
from strata.agent.schemas import AgentAnswer
from strata.db.models import Collection, Conversation, Query
from strata.providers.types import ProviderError
from strata.providers.usage import usage_label, usage_scope
from strata.retrieval.types import RetrievalFilters, RetrievalMode

logger = logging.getLogger(__name__)


class AgentService:
    def __init__(self, agent: RAGAgent, sessionmaker: async_sessionmaker[AsyncSession]) -> None:
        self.agent = agent
        self.sessionmaker = sessionmaker

    async def _conversation(
        self, conversation_id: uuid.UUID | None, collection: Collection, user_id: uuid.UUID
    ) -> Conversation:
        """Continue the caller's conversation, or start a new one. An id that
        belongs to another user or collection silently starts a new one, so
        memory can never leak across users."""
        async with self.sessionmaker() as session:
            if conversation_id is not None:
                existing = await session.get(Conversation, conversation_id)
                if existing and (existing.user_id, existing.collection_id) == (
                    user_id,
                    collection.id,
                ):
                    return existing
            conversation = Conversation(
                id=uuid.uuid4(), user_id=user_id, collection_id=collection.id, turns=0
            )
            session.add(conversation)
            await session.commit()
            return conversation

    async def stream(
        self,
        collection: Collection,
        question: str,
        *,
        user_id: uuid.UUID,
        conversation_id: uuid.UUID | None = None,
        retrieval_mode: RetrievalMode = "hybrid_rerank",
        filters: RetrievalFilters | None = None,
        persist: bool = True,
        state_sink: dict[str, Any] | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """Yield agent events; the last one is `{"type": "answer", ...}`."""
        started = time.perf_counter()
        conversation = (
            await self._conversation(conversation_id, collection, user_id)
            if persist
            else Conversation(id=uuid.uuid4(), user_id=user_id, collection_id=collection.id)
        )
        inputs: AgentState = {
            "question": question,
            "summary": conversation.summary,
            "collection": collection,
            "filters": filters,
            "retrieval_mode": retrieval_mode,
        }
        state: dict[str, Any] = {}
        with usage_scope() as ledger:
            async for event in self.agent.stream(inputs):
                if event["type"] == "state":
                    state = event["state"]
                else:
                    yield event

            if state_sink is not None:
                state_sink.update(state)
            answer = AgentAnswer(
                answer=state["answer"],
                status=state["status"],
                citations=state.get("citations", []),
                grounded=state.get("grounded"),
                groundedness=state.get("groundedness"),
                route=state["route"],
                sub_queries=state.get("sub_queries", []),
                attempts=state.get("attempts", 0),
                conversation_id=conversation.id,
                latency_ms=round((time.perf_counter() - started) * 1000, 1),
                input_tokens=ledger.usage.input_tokens,
                output_tokens=ledger.usage.output_tokens,
                cost_usd=round(ledger.cost_usd, 6),
                degraded=state.get("degraded", []),
            )
            if persist:
                answer.query_id = await self._save_query(
                    collection, conversation, user_id, question, retrieval_mode, answer
                )
            yield {"type": "answer", **answer.model_dump(mode="json")}

            # Memory is updated after the answer has been sent, so the summary
            # call adds no latency the user waits for.
            if persist:
                await self._update_memory(conversation, question, answer.answer)

    async def ask(self, collection: Collection, question: str, **kwargs: Any) -> AgentAnswer:
        """Non-streaming convenience wrapper (MCP tool, evals)."""
        answer: dict[str, Any] | None = None
        async for event in self.stream(collection, question, **kwargs):
            if event["type"] == "answer":
                answer = event
        assert answer is not None
        payload = {k: v for k, v in answer.items() if k != "type"}
        return AgentAnswer.model_validate(payload)

    async def _save_query(
        self,
        collection: Collection,
        conversation: Conversation,
        user_id: uuid.UUID,
        question: str,
        mode: RetrievalMode,
        answer: AgentAnswer,
    ) -> uuid.UUID:
        async with self.sessionmaker() as session:
            row = Query(
                user_id=user_id,
                collection_id=collection.id,
                conversation_id=conversation.id,
                question=question,
                answer=answer.answer,
                citations=[c.model_dump(mode="json") for c in answer.citations],
                grounded=answer.grounded,
                groundedness=answer.groundedness,
                retrieval_mode=mode,
                route=answer.route,
                status=answer.status,
                cache_hit=False,
                latency_ms=answer.latency_ms,
                input_tokens=answer.input_tokens,
                output_tokens=answer.output_tokens,
                cost_usd=answer.cost_usd,
            )
            session.add(row)
            await session.commit()
            return row.id

    async def _update_memory(self, conversation: Conversation, question: str, answer: str) -> None:
        try:
            with usage_label("memory"):
                summary = await self.agent.llm.complete(
                    prompts.summarize_messages(conversation.summary, question, answer),
                    temperature=0.0,
                    max_tokens=250,
                )
        except ProviderError as exc:
            logger.warning("memory summary failed (%s); keeping the previous summary", exc)
            return
        async with self.sessionmaker() as session:
            row = await session.get(Conversation, conversation.id)
            if row is not None:
                row.summary = summary.text.strip()[:2000]
                row.turns += 1
                await session.commit()


def get_agent_service() -> AgentService:
    """FastAPI dependency."""
    from strata.config import get_settings
    from strata.db.session import get_sessionmaker
    from strata.providers.factory import get_llm
    from strata.retrieval.retriever import get_retriever

    settings = get_settings()
    agent = RAGAgent(
        get_llm(),
        get_retriever(),
        context_k=settings.agent_context_k,
        context_token_budget=settings.agent_context_token_budget,
        critic_threshold=settings.critic_threshold,
        max_refinements=settings.agent_max_refinements,
    )
    return AgentService(agent, get_sessionmaker())
