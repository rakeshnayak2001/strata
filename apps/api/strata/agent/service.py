"""Run the agent for one request: load memory, stream the graph, persist the
query, update memory. Shared by the HTTP endpoint, the MCP `ask` tool and
the eval harness, so all three measure exactly the same thing."""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections.abc import AsyncIterator
from typing import Any

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from strata.agent import prompts
from strata.agent.graph import AgentState, RAGAgent
from strata.agent.schemas import AgentAnswer
from strata.cache.semantic import SemanticCache, config_hash
from strata.db.models import Collection, Conversation, Query
from strata.observability.traces import TraceBuilder, save_trace
from strata.providers.types import ProviderError
from strata.providers.usage import UsageLedger, usage_label, usage_scope
from strata.retrieval.types import RetrievalFilters, RetrievalMode

logger = logging.getLogger(__name__)

# Memory updates still being written, by conversation. The answer is sent before
# its turn is summarised, so a client can follow up (or hang up) first. Updates
# therefore run in their own task, and the next turn waits for the pending one.
_pending_memory: dict[uuid.UUID, asyncio.Task[None]] = {}
MEMORY_WAIT_S = 10.0


async def _settle_memory(conversation_id: uuid.UUID) -> None:
    task = _pending_memory.get(conversation_id)
    if task is not None:
        await asyncio.wait({task}, timeout=MEMORY_WAIT_S)


class AgentService:
    def __init__(
        self,
        agent: RAGAgent,
        sessionmaker: async_sessionmaker[AsyncSession],
        *,
        cache: SemanticCache | None = None,
        traces_enabled: bool = True,
    ) -> None:
        self.agent = agent
        self.sessionmaker = sessionmaker
        self.cache = cache
        self.traces_enabled = traces_enabled

    async def _conversation(
        self, conversation_id: uuid.UUID | None, collection: Collection, user_id: uuid.UUID
    ) -> Conversation:
        """Continue the caller's conversation, or start a new one. An id that
        belongs to another user or collection silently starts a new one, so
        memory can never leak across users."""
        if conversation_id is not None:
            await _settle_memory(conversation_id)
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
        replay_cache: bool = False,
        state_sink: dict[str, Any] | None = None,
        trace: TraceBuilder | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """Yield agent events; the last one is `{"type": "answer", ...}`.

        With `persist` (the API and MCP), the query, a trace and the
        conversation memory are stored, and the semantic cache is used. Evals
        pass `persist=False`: nothing is stored and the cache is bypassed, so
        every case measures the real pipeline.

        `state_sink`, if given, receives the graph's final state (including the
        retrieved `context`), which the eval harness needs to judge faithfulness,
        and the `conversation_id` as soon as it is known.

        `trace` continues a trace the caller already started, so time spent before
        the agent (speech-to-text) is part of the same request.
        """
        started = time.perf_counter()
        trace = trace or TraceBuilder("ask")
        if persist:
            conversation = await self._conversation(conversation_id, collection, user_id)
        else:
            # Evals and other one-off runs: no stored conversation, no memory.
            conversation = Conversation(
                id=uuid.uuid4(), user_id=user_id, collection_id=collection.id
            )

        if state_sink is not None:
            state_sink["conversation_id"] = conversation.id

        with usage_scope() as ledger:
            try:
                # A follow-up depends on the conversation, so only first turns
                # (standalone questions) can be answered from the cache.
                cache_key = vector = None
                if (
                    self.cache is not None
                    and (persist or replay_cache)
                    and conversation_id is None
                    and self.agent.retriever.embedder.model == collection.embedding_model
                ):
                    cache_key = config_hash(
                        collection,
                        mode=retrieval_mode,
                        llm_model=self.agent.llm.model,
                        filters=filters,
                        user_id=user_id,
                        policy={
                            "threshold": self.agent.critic_threshold,
                            "refinements": self.agent.max_refinements,
                            "context_k": self.agent.context_k,
                            "budget": self.agent.context_token_budget,
                            "reranker": self.agent.retriever.reranker.model,
                            "candidates": self.agent.retriever.candidates,
                            "rrf_k": self.agent.retriever.rrf_k,
                        },
                    )
                    lookup_started = time.perf_counter()
                    try:
                        with usage_label("cache"):
                            vector = await self.agent.retriever.embedder.embed_query(question)
                        hit = await self.cache.lookup(collection.id, cache_key, vector, question)
                    except (ProviderError, SQLAlchemyError):
                        if replay_cache:
                            raise
                        logger.warning("Cache unavailable, continuing with retrieval")
                        cache_key = None
                        hit = None
                    trace.add_span(
                        "cache:lookup",
                        "cache",
                        (time.perf_counter() - lookup_started) * 1000,
                        hit=hit is not None,
                        similarity=hit.similarity if hit else None,
                    )
                    if hit is not None:
                        yield {
                            "type": "cache_hit",
                            "similarity": hit.similarity,
                            "matched_question": hit.query_text
                            if hit.query_text == question
                            else None,
                            "lookup_ms": hit.lookup_ms,
                        }
                        answer = AgentAnswer.model_validate(
                            {
                                **hit.response,
                                "conversation_id": conversation.id,
                                "latency_ms": round((time.perf_counter() - started) * 1000, 1),
                                "input_tokens": ledger.usage.input_tokens,
                                "output_tokens": ledger.usage.output_tokens,
                                "cost_usd": round(ledger.cost_usd, 6),
                                "cache_hit": True,
                                "cached_question": hit.query_text
                                if hit.query_text == question
                                else None,
                            }
                        )
                        if not persist:
                            yield {"type": "answer", **answer.model_dump(mode="json")}
                            return
                        async for event in self._finish(
                            collection, conversation, user_id, question, retrieval_mode,
                            answer, trace, ledger, chunk_ids=[str(c.chunk_id)
                                                             for c in answer.citations],
                        ):  # fmt: skip
                            yield event
                        return

                inputs: AgentState = {
                    "question": question,
                    "question_vector": vector,
                    "summary": conversation.summary,
                    "collection": collection,
                    "filters": filters,
                    "retrieval_mode": retrieval_mode,
                }
                state: dict[str, Any] = {}
                async for event in self.agent.stream(inputs):
                    if event["type"] == "state":
                        state = event["state"]
                    else:
                        trace.on_event(event)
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
            except Exception as exc:
                if persist and self.traces_enabled:
                    trace.add_model_calls(ledger)
                    spans = trace.finish("error", question=question, error=str(exc)[:500])
                    await save_trace(
                        self.sessionmaker, trace, spans,
                        user_id=user_id, query_id=None, ledger=ledger, status="error",
                    )  # fmt: skip
                raise

            # Only verified answers are reusable; never abstentions or small talk.
            if (
                cache_key
                and vector is not None
                and self.cache is not None
                and answer.grounded
                and not answer.degraded
            ):
                response = answer.model_dump(
                    mode="json",
                    include={"answer", "status", "citations", "grounded", "groundedness",
                             "route", "sub_queries", "attempts", "degraded"},
                )  # fmt: skip
                try:
                    await self.cache.store(
                        collection.id,
                        cache_key,
                        question,
                        vector,
                        response,
                        revision=collection.content_revision,
                    )
                except SQLAlchemyError:
                    if replay_cache:
                        raise
                    logger.warning("Could not cache verified answer")

            if not persist:
                yield {"type": "answer", **answer.model_dump(mode="json")}
                return

            context_ids = [str(c.chunk_id) for c in state.get("context", [])]
            async for event in self._finish(
                collection, conversation, user_id, question, retrieval_mode,
                answer, trace, ledger, chunk_ids=context_ids,
            ):  # fmt: skip
                yield event

    async def _finish(
        self,
        collection: Collection,
        conversation: Conversation,
        user_id: uuid.UUID,
        question: str,
        mode: RetrievalMode,
        answer: AgentAnswer,
        trace: TraceBuilder,
        ledger: UsageLedger,
        *,
        chunk_ids: list[str],
    ) -> AsyncIterator[dict[str, Any]]:
        """Store the query and its trace, send the answer, then update memory."""
        answer.query_id = await self._save_query(
            collection, conversation, user_id, question, mode, answer
        )
        if self.traces_enabled:
            trace.add_model_calls(ledger)
            spans = trace.finish(
                "ok",
                question=question,
                collection_id=str(collection.id),
                route=answer.route,
                outcome=answer.status,
                grounded=answer.grounded,
                groundedness=answer.groundedness,
                cache_hit=answer.cache_hit,
                retrieval_mode=mode,
                retrieved_chunk_ids=chunk_ids,
            )
            answer.trace_id = await save_trace(
                self.sessionmaker, trace, spans,
                user_id=user_id, query_id=answer.query_id, ledger=ledger, status="ok",
            )  # fmt: skip
        # The summary call adds no latency the user waits for: it runs beside the
        # answer, in a task that outlives a client closing the stream. A cache hit
        # still extends the conversation, so follow-ups resolve against it.
        update = self._remember(conversation.id, question, answer.answer)
        yield {"type": "answer", **answer.model_dump(mode="json")}
        await asyncio.wait({update})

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
                cache_hit=answer.cache_hit,
                latency_ms=answer.latency_ms,
                input_tokens=answer.input_tokens,
                output_tokens=answer.output_tokens,
                cost_usd=answer.cost_usd,
            )
            session.add(row)
            await session.commit()
            return row.id

    def remember_interrupted(self, conversation_id: uuid.UUID, question: str) -> None:
        """The user cut this question off. Keep it in memory, so "what about for
        High Court judges?" still has something to refer to."""
        self._remember(conversation_id, question, "(The user interrupted before the answer.)")

    def _remember(
        self, conversation_id: uuid.UUID, question: str, answer: str
    ) -> asyncio.Task[None]:
        previous = _pending_memory.get(conversation_id)
        task = asyncio.create_task(self._update_memory(conversation_id, question, answer, previous))
        _pending_memory[conversation_id] = task

        def finished(done: asyncio.Task[None]) -> None:
            if _pending_memory.get(conversation_id) is done:
                del _pending_memory[conversation_id]
            if not done.cancelled() and (error := done.exception()) is not None:
                logger.error("memory update failed", exc_info=error)

        task.add_done_callback(finished)
        return task

    async def _update_memory(
        self,
        conversation_id: uuid.UUID,
        question: str,
        answer: str,
        previous: asyncio.Task[None] | None = None,
    ) -> None:
        if previous is not None:  # turns are summarised in order
            await asyncio.wait({previous}, timeout=MEMORY_WAIT_S)
        async with self.sessionmaker() as session:
            row = await session.get(Conversation, conversation_id)
            before = row.summary if row is not None else None
        try:
            with usage_label("memory"):
                summary = await self.agent.llm.complete(
                    prompts.summarize_messages(before, question, answer),
                    temperature=0.0,
                    max_tokens=250,
                )
        except ProviderError as exc:
            logger.warning("memory summary failed (%s); keeping the previous summary", exc)
            return
        async with self.sessionmaker() as session:
            row = await session.get(Conversation, conversation_id)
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
    cache = None
    if settings.semantic_cache_enabled:
        from strata.cache.semantic import get_semantic_cache

        cache = get_semantic_cache()
    return AgentService(
        agent, get_sessionmaker(), cache=cache, traces_enabled=settings.traces_enabled
    )
