"""The agent: an explicit LangGraph state machine.

    router ─┬─ small_talk ─────────────────────────────────────► END
            ├─ lookup ──────────────┐
            └─ complex ── planner ──┴─► retriever ─► select ─┬─► generator ─► critic
                                           ▲                 └─► abstain ─► END
                                           │
                          critic ─┬─ grounded ──────────────────► finalize ─► END
                                  ├─ ungrounded, can refine ───► refine ─► retriever
                                  └─ ungrounded, out of tries ─► abstain ─► END

- router:    small talk / single lookup / complex, plus a standalone rewrite of
             follow-ups using the conversation summary (structured output).
- planner:   complex questions become 2-4 sub-queries (structured output).
- retriever: hybrid search + rerank for every (sub-)query, concurrently.
- select:    interleave the per-query rankings so every sub-query is
             represented, drop near-duplicates, fit a token budget, number [1..n].
- generator: streams an answer that cites [n].
- critic:    LLM-as-judge checks each claim against its cited passages. If the
             answer isn't grounded and the critic suggests a better query, the
             graph retrieves once more and regenerates; otherwise it abstains.

Every node emits `node_start` / `node_end` events (duration, tokens, cost and
a summary of its output) through LangGraph's custom stream, and the generator
also emits `token` events, so the UI can draw the agent thinking live.
"""

from __future__ import annotations

import asyncio
import functools
import re
import time
from collections.abc import AsyncIterator, Callable, Coroutine
from typing import Any, Literal, Protocol, TypedDict

from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph

from strata.agent import prompts
from strata.agent.schemas import (
    ABSTAIN_ANSWER,
    Citation,
    Critique,
    Plan,
    Route,
    RouteDecision,
)
from strata.db.models import Collection
from strata.ingestion.tokens import count_tokens
from strata.providers.base import LLMProvider
from strata.providers.usage import usage_label, usage_scope
from strata.retrieval.fusion import near_duplicate_indexes
from strata.retrieval.retriever import Retriever
from strata.retrieval.types import RetrievalFilters, RetrievalMode, RetrievedChunk


class AgentState(TypedDict, total=False):
    # inputs
    question: str
    summary: str | None
    collection: Collection
    filters: RetrievalFilters | None
    retrieval_mode: RetrievalMode
    # router / planner
    route: Route
    standalone_question: str
    sub_queries: list[str]
    # retrieval
    pending_queries: list[str]
    result_lists: list[list[RetrievedChunk]]
    context: list[RetrievedChunk]
    degraded: list[str]
    # per (sub-)query stage timings from the retriever: embed, vector, bm25, fuse, rerank
    question_vector: list[float] | None
    retrieval_timings: list[dict[str, Any]]
    attempts: int
    # generation / critique
    answer: str
    critique: Critique
    groundedness: float | None
    grounded: bool | None
    citations: list[Citation]
    status: Literal["answered", "abstained", "small_talk"]


class NodeFn(Protocol):
    # A Protocol (not Callable[...]) because LangGraph's node protocol calls
    # nodes with a parameter named `state`.
    def __call__(self, state: AgentState) -> Coroutine[Any, Any, dict[str, Any]]: ...


_CITATION = re.compile(r"\[(\d+)\]")


def cited_numbers(answer: str, n_context: int) -> list[int]:
    """Citation numbers used in the answer that point at a real passage."""
    seen: dict[int, None] = {}
    for match in _CITATION.finditer(answer):
        number = int(match.group(1))
        if 1 <= number <= n_context:
            seen[number] = None
    return list(seen)


def is_abstention(answer: str) -> bool:
    return "don't know based on these documents" in answer.lower().replace("\u2019", "'")


def _summarise(update: dict[str, Any]) -> dict[str, Any]:
    """A small, JSON-safe view of a node's output for the timeline UI."""
    out: dict[str, Any] = {}
    for key, value in update.items():
        if key in ("route", "standalone_question", "sub_queries", "pending_queries", "status",
                   "groundedness", "grounded", "attempts", "degraded",
                   "retrieval_timings"):  # fmt: skip
            out[key] = value
        elif key == "context":
            out["context"] = [
                {
                    "n": i,
                    "chunk_id": str(c.chunk_id),
                    "title": c.document_title,
                    "heading": c.heading_path[-1] if c.heading_path else None,
                }
                for i, c in enumerate(value, start=1)
            ]
        elif key == "result_lists":
            out["retrieved"] = [len(lst) for lst in value]
        elif key == "critique":
            out["claims"] = [c.model_dump() for c in value.claims]
            out["refined_query"] = value.refined_query
        elif key == "answer":
            out["answer_chars"] = len(value)
    return out


def instrumented(name: str) -> Callable[[NodeFn], NodeFn]:
    """Emit start/end events around a node and attribute its token usage."""

    def decorate(fn: NodeFn) -> NodeFn:
        @functools.wraps(fn)
        async def wrapper(state: AgentState) -> dict[str, Any]:
            write = get_stream_writer()
            write({"type": "node_start", "node": name, "ts": time.time()})
            started = time.perf_counter()
            with usage_scope() as ledger, usage_label(name):
                try:
                    update = await fn(state)
                except Exception as exc:
                    write({"type": "node_error", "node": name, "error": str(exc)})
                    raise
            write(
                {
                    "type": "node_end",
                    "node": name,
                    "duration_ms": round((time.perf_counter() - started) * 1000, 1),
                    "input_tokens": ledger.usage.input_tokens,
                    "output_tokens": ledger.usage.output_tokens,
                    "cost_usd": round(ledger.cost_usd, 6),
                    "output": _summarise(update),
                }
            )
            return update

        return wrapper

    return decorate


class RAGAgent:
    def __init__(
        self,
        llm: LLMProvider,
        retriever: Retriever,
        *,
        context_k: int = 6,
        context_token_budget: int = 3000,
        critic_threshold: float = 0.8,
        max_refinements: int = 1,
    ) -> None:
        self.llm = llm
        self.retriever = retriever
        self.context_k = context_k
        self.context_token_budget = context_token_budget
        self.critic_threshold = critic_threshold
        self.max_refinements = max_refinements
        self.graph = self._build()

    # --- nodes ----------------------------------------------------------------

    async def router(self, state: AgentState) -> dict[str, Any]:
        decision = await self.llm.structured(
            prompts.router_messages(state["question"], state.get("summary")),
            RouteDecision,
            max_tokens=300,
        )
        standalone = decision.value.standalone_question.strip() or state["question"]
        return {
            "route": decision.value.route,
            "standalone_question": standalone,
            "sub_queries": [standalone],
            "pending_queries": [standalone],
            "attempts": 0,
            "result_lists": [],
            "degraded": [],
        }

    async def planner(self, state: AgentState) -> dict[str, Any]:
        plan = await self.llm.structured(
            prompts.planner_messages(state["standalone_question"]), Plan, max_tokens=300
        )
        queries = list(dict.fromkeys(q.strip() for q in plan.value.sub_queries if q.strip()))
        queries = queries or [state["standalone_question"]]
        return {"sub_queries": queries, "pending_queries": queries}

    async def retriever_node(self, state: AgentState) -> dict[str, Any]:
        results = await asyncio.gather(
            *(
                self.retriever.search(
                    state["collection"],
                    query,
                    top_k=self.context_k,
                    mode=state.get("retrieval_mode", "hybrid_rerank"),
                    filters=state.get("filters"),
                    query_vector=state.get("question_vector")
                    if query == state["question"]
                    else None,
                )
                for query in state["pending_queries"]
            )
        )
        degraded = sorted({*state.get("degraded", []), *(d for r in results for d in r.degraded)})
        timings = [
            {"query": r.query, "mode": r.mode, "hits": len(r.chunks), **r.timings_ms}
            for r in results
        ]
        return {
            "result_lists": [*state.get("result_lists", []), *[r.chunks for r in results]],
            "attempts": state.get("attempts", 0) + 1,
            "degraded": degraded,
            "retrieval_timings": timings,
        }

    async def select(self, state: AgentState) -> dict[str, Any]:
        """Round-robin over the per-query rankings: every sub-query gets its
        best chunk in before any gets its second, so a comparison question
        never ends up with context about only one side."""
        lists = state.get("result_lists", [])
        ordered: list[RetrievedChunk] = []
        seen = set()
        for rank in range(max((len(lst) for lst in lists), default=0)):
            for lst in lists:
                if rank < len(lst) and lst[rank].chunk_id not in seen:
                    seen.add(lst[rank].chunk_id)
                    ordered.append(lst[rank])
        drop = near_duplicate_indexes([c.content for c in ordered])
        ordered = [c for i, c in enumerate(ordered) if i not in drop]

        # A refinement round may add context beyond the first round's k.
        limit = self.context_k + (state.get("attempts", 1) - 1) * 3
        context: list[RetrievedChunk] = []
        tokens = 0
        for chunk in ordered:
            cost = count_tokens(chunk.content)
            if context and (len(context) >= limit or tokens + cost > self.context_token_budget):
                break
            context.append(chunk)
            tokens += cost
        return {"context": context}

    async def generator(self, state: AgentState) -> dict[str, Any]:
        write = get_stream_writer()
        if state.get("answer"):
            write({"type": "draft_discarded", "reason": "regenerating with more context"})
        parts: list[str] = []
        messages = prompts.generator_messages(state["standalone_question"], state["context"])
        async for delta in self.llm.stream(messages, temperature=0.1, max_tokens=1200):
            parts.append(delta)
            write({"type": "token", "text": delta})
        return {"answer": "".join(parts).strip()}

    async def critic(self, state: AgentState) -> dict[str, Any]:
        answer, context = state["answer"], state["context"]
        critique = (
            await self.llm.structured(
                prompts.critic_messages(state["standalone_question"], answer, context),
                Critique,
                max_tokens=1200,
            )
        ).value
        if is_abstention(answer):
            groundedness, grounded = None, False
        elif not critique.claims:
            # A judge that finds no claims in a real answer is not evidence of grounding.
            groundedness, grounded = 0.0, False
        else:
            supported = sum(c.supported for c in critique.claims)
            groundedness = round(supported / len(critique.claims), 3)
            grounded = groundedness >= self.critic_threshold
        if grounded and not cited_numbers(answer, len(context)):
            grounded = False  # an uncited answer can't be traced to sources
        return {"critique": critique, "groundedness": groundedness, "grounded": grounded}

    async def refine(self, state: AgentState) -> dict[str, Any]:
        refined = state["critique"].refined_query or state["standalone_question"]
        return {"pending_queries": [refined]}

    async def finalize(self, state: AgentState) -> dict[str, Any]:
        context = state["context"]
        citations = [
            Citation(
                number=n,
                chunk_id=context[n - 1].chunk_id,
                document_id=context[n - 1].document_id,
                document_title=context[n - 1].document_title,
                heading_path=context[n - 1].heading_path,
                page_start=context[n - 1].page_start,
                page_end=context[n - 1].page_end,
                source_uri=context[n - 1].source_uri,
                snippet=context[n - 1].content[:600],
            )
            for n in cited_numbers(state["answer"], len(context))
        ]
        return {"citations": citations, "status": "answered"}

    async def abstain(self, state: AgentState) -> dict[str, Any]:
        if state.get("answer") and not is_abstention(state["answer"]):
            get_stream_writer()({"type": "draft_discarded", "reason": "answer was not grounded"})
        return {"answer": ABSTAIN_ANSWER, "citations": [], "status": "abstained"}

    async def small_talk(self, state: AgentState) -> dict[str, Any]:
        write = get_stream_writer()
        parts: list[str] = []
        messages = prompts.small_talk_messages(state["question"], state.get("summary"))
        async for delta in self.llm.stream(messages, temperature=0.5, max_tokens=200):
            parts.append(delta)
            write({"type": "token", "text": delta})
        return {
            "answer": "".join(parts).strip(),
            "citations": [],
            "status": "small_talk",
            "grounded": None,
            "groundedness": None,
        }

    # --- edges ------------------------------------------------------------------

    @staticmethod
    def after_router(state: AgentState) -> str:
        return {"small_talk": "small_talk", "lookup": "retriever", "complex": "planner"}[
            state["route"]
        ]

    @staticmethod
    def after_select(state: AgentState) -> str:
        return "generator" if state["context"] else "abstain"

    def after_critic(self, state: AgentState) -> str:
        if state.get("grounded"):
            return "finalize"
        can_retry = state.get("attempts", 1) <= self.max_refinements
        if can_retry and state["critique"].refined_query:
            return "refine"
        return "abstain"

    def _build(self) -> Any:
        graph = StateGraph(AgentState)
        nodes: dict[str, NodeFn] = {
            "router": self.router,
            "planner": self.planner,
            "retriever": self.retriever_node,
            "select": self.select,
            "generator": self.generator,
            "critic": self.critic,
            "refine": self.refine,
            "finalize": self.finalize,
            "abstain": self.abstain,
            "small_talk": self.small_talk,
        }
        for name, fn in nodes.items():
            graph.add_node(name, instrumented(name)(fn))
        graph.add_edge(START, "router")
        graph.add_conditional_edges("router", self.after_router)
        graph.add_edge("planner", "retriever")
        graph.add_edge("retriever", "select")
        graph.add_conditional_edges("select", self.after_select)
        graph.add_edge("generator", "critic")
        graph.add_conditional_edges("critic", self.after_critic)
        graph.add_edge("refine", "retriever")
        for terminal in ("finalize", "abstain", "small_talk"):
            graph.add_edge(terminal, END)
        return graph.compile()

    # --- running ----------------------------------------------------------------

    async def stream(self, inputs: AgentState) -> AsyncIterator[dict[str, Any]]:
        """Yield UI events as they happen, then `{"type": "state", "state": ...}`."""
        final: dict[str, Any] = {}
        async for mode, payload in self.graph.astream(inputs, stream_mode=["custom", "values"]):
            if mode == "custom":
                yield payload
            else:
                final = payload
        yield {"type": "state", "state": final}
