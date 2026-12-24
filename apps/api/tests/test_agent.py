"""The agent graph, with a stub retriever and a scripted LLM (no database)."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import pytest
from pydantic import BaseModel

from strata.agent.graph import AgentState, RAGAgent, cited_numbers
from strata.agent.offline import offline_brain
from strata.agent.schemas import ABSTAIN_ANSWER, ClaimVerdict, Critique, Plan, RouteDecision
from strata.db.models import Collection
from strata.providers.llm.fake import FakeLLM
from strata.providers.types import Message
from strata.retrieval.rerank import NoopReranker
from strata.retrieval.retriever import Retriever
from strata.retrieval.types import RetrievalResult, RetrievedChunk

COLLECTION = Collection(id=uuid.uuid4(), name="Test", embedding_model="fake-embedding")


def chunk(text: str, heading: str, title: str = "Constitution") -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=uuid.uuid4(),
        document_id=uuid.uuid4(),
        document_title=title,
        content=text,
        ordinal=0,
        heading_path=[heading],
        page_start=1,
        page_end=1,
        source_uri="doc.pdf",
    )


ART21 = chunk("No person shall be deprived of his life or personal liberty.", "Article 21")
ART14 = chunk("The State shall not deny to any person equality before the law.", "Article 14")
REPO = chunk("The repo rate is the rate at which the Reserve Bank lends to banks.", "Repo", "RBI")


class StubRetriever(Retriever):
    """Returns canned chunks per query keyword and records the queries."""

    def __init__(self, table: dict[str, list[RetrievedChunk]]) -> None:
        super().__init__(None, None, NoopReranker())  # type: ignore[arg-type]
        self.table = table
        self.queries: list[str] = []

    async def search(self, collection: Collection, query: str, **_: Any) -> RetrievalResult:
        self.queries.append(query)
        hits = next((v for k, v in self.table.items() if k in query.lower()), [])
        return RetrievalResult(query=query, mode="hybrid_rerank", chunks=list(hits))


Handler = Callable[[str], "str | BaseModel"]


def scripted(**tasks: Handler) -> FakeLLM:
    """An LLM that answers the named TASKs with the given functions, and
    everything else with the offline brain."""

    def handler(messages: list[Message], schema: type[BaseModel] | None) -> str | BaseModel:
        system = messages[0].content
        task = system.split("\n", 1)[0].removeprefix("TASK:").strip()
        if task in tasks:
            return tasks[task](messages[-1].content)
        return offline_brain(messages, schema)

    return FakeLLM(handler=handler)


async def run(agent: RAGAgent, question: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    events, state = [], {}
    inputs: AgentState = {"question": question, "summary": None, "collection": COLLECTION}
    async for event in agent.stream(inputs):
        if event["type"] == "state":
            state = event["state"]
        else:
            events.append(event)
    return events, state


def nodes(events: list[dict[str, Any]]) -> list[str]:
    return [e["node"] for e in events if e["type"] == "node_end"]


async def test_lookup_path_answers_with_citations() -> None:
    agent = RAGAgent(FakeLLM(handler=offline_brain), StubRetriever({"liberty": [ART21, ART14]}))
    events, state = await run(agent, "What protects personal liberty?")

    assert nodes(events) == ["router", "retriever", "select", "generator", "critic", "finalize"]
    assert state["status"] == "answered"
    assert state["grounded"] is True and state["groundedness"] == 1.0
    assert "[1]" in state["answer"]
    (citation,) = [c for c in state["citations"] if c.number == 1]
    assert citation.chunk_id == ART21.chunk_id
    assert citation.heading_path == ["Article 21"]
    tokens = "".join(e["text"] for e in events if e["type"] == "token")
    assert tokens.strip() == state["answer"]


async def test_node_events_carry_timing_and_output() -> None:
    agent = RAGAgent(FakeLLM(handler=offline_brain), StubRetriever({"liberty": [ART21]}))
    events, _ = await run(agent, "personal liberty?")
    starts = [e["node"] for e in events if e["type"] == "node_start"]
    assert starts == nodes(events)
    router_end = next(e for e in events if e["type"] == "node_end" and e["node"] == "router")
    assert router_end["output"]["route"] == "lookup"
    assert router_end["duration_ms"] >= 0
    assert router_end["input_tokens"] > 0  # usage attributed to the node
    select_end = next(e for e in events if e["type"] == "node_end" and e["node"] == "select")
    assert select_end["output"]["context"][0]["heading"] == "Article 21"


async def test_small_talk_skips_retrieval() -> None:
    retriever = StubRetriever({})
    events, state = await run(RAGAgent(FakeLLM(handler=offline_brain), retriever), "Hello there!")
    assert nodes(events) == ["router", "small_talk"]
    assert state["status"] == "small_talk"
    assert retriever.queries == []


async def test_complex_question_is_planned_and_every_part_gets_context() -> None:
    retriever = StubRetriever({"liberty": [ART21, ART14], "repo": [REPO]})
    llm = scripted(
        route=lambda _u: RouteDecision(route="complex", standalone_question="liberty and repo"),
        plan=lambda _u: Plan(sub_queries=["personal liberty", "repo rate"]),
    )
    agent = RAGAgent(llm, retriever, context_k=2)
    events, state = await run(agent, "Compare liberty and the repo rate")
    assert nodes(events)[:3] == ["router", "planner", "retriever"]
    assert sorted(retriever.queries) == ["personal liberty", "repo rate"]
    # Round-robin selection: both sub-queries' best chunk, before ART14.
    assert [c.chunk_id for c in state["context"]] == [ART21.chunk_id, REPO.chunk_id]


async def test_critic_triggers_one_refinement_round() -> None:
    retriever = StubRetriever({"article 14": [ART14], "equality": [ART14]})
    critiques = iter(
        [
            Critique(
                claims=[ClaimVerdict(claim="x", supported=False)],
                refined_query="article 14 equality",
            ),
            Critique(claims=[ClaimVerdict(claim="y", supported=True, citations=[1])]),
        ]
    )
    answers = iter(["A first, unsupported draft [1].", "Equality before the law [1]."])
    llm = scripted(critique=lambda _u: next(critiques), answer=lambda _u: next(answers))
    events, state = await run(RAGAgent(llm, retriever), "What does equality mean?")

    assert nodes(events) == [
        "router", "retriever", "select", "generator", "critic",
        "refine", "retriever", "select", "generator", "critic", "finalize",
    ]  # fmt: skip
    assert retriever.queries[-1] == "article 14 equality"
    assert state["attempts"] == 2
    assert state["answer"] == "Equality before the law [1]."
    assert any(e["type"] == "draft_discarded" for e in events)


async def test_abstains_when_still_ungrounded_after_refinement() -> None:
    retriever = StubRetriever({"": [ART21]})
    unsupported = Critique(
        claims=[ClaimVerdict(claim="made up", supported=False)], refined_query="something else"
    )
    llm = scripted(critique=lambda _u: unsupported, answer=lambda _u: "Invented fact [1].")
    events, state = await run(RAGAgent(llm, retriever), "Tell me something")
    assert nodes(events)[-1] == "abstain"
    assert nodes(events).count("retriever") == 2  # exactly one refinement
    assert state["answer"] == ABSTAIN_ANSWER
    assert state["status"] == "abstained" and state["citations"] == []
    discarded = [e for e in events if e["type"] == "draft_discarded"]
    assert discarded[-1]["reason"] == "answer was not grounded"


async def test_abstains_without_generating_when_nothing_is_retrieved() -> None:
    llm = FakeLLM(handler=offline_brain)
    events, state = await run(RAGAgent(llm, StubRetriever({})), "What is the GDP of Mars?")
    assert nodes(events) == ["router", "retriever", "select", "abstain"]
    assert state["answer"] == ABSTAIN_ANSWER


async def test_uncited_answer_is_not_grounded() -> None:
    supported = Critique(claims=[ClaimVerdict(claim="a", supported=True)])
    llm = scripted(critique=lambda _u: supported, answer=lambda _u: "No citations here.")
    _, state = await run(RAGAgent(llm, StubRetriever({"": [ART21]})), "liberty")
    assert state["grounded"] is False
    assert state["status"] == "abstained"


async def test_partially_supported_answer_below_threshold() -> None:
    claims = [ClaimVerdict(claim=str(i), supported=i < 3) for i in range(4)]  # 3 of 4
    llm = scripted(critique=lambda _u: Critique(claims=claims), answer=lambda _u: "Fact [1].")
    strict = RAGAgent(llm, StubRetriever({"": [ART21]}), critic_threshold=0.8)
    lenient = RAGAgent(llm, StubRetriever({"": [ART21]}), critic_threshold=0.7)
    _, s1 = await run(strict, "q")
    _, s2 = await run(lenient, "q")
    assert (s1["groundedness"], s1["status"]) == (0.75, "abstained")
    assert s2["status"] == "answered"


def test_cited_numbers_ignores_out_of_range_and_duplicates() -> None:
    assert cited_numbers("A [2] B [1][2] C [9] D [0]", 3) == [2, 1]


def test_offline_answers_quote_the_top_passage_or_none() -> None:
    context = (
        "[1] Article 21\n[Note on life.] No person shall be deprived of his life or liberty.\n\n"
        "[2] Article 20\n(2) No person shall be punished for the same offence twice.\n\n"
        "[3] Article 14\nThe State shall not deny equality before the law."
    )

    def answer(question: str) -> str:
        user = f"QUESTION:\n{question}\n\nCONTEXT:\n{context}"
        messages = [Message("system", "TASK: answer"), Message("user", user)]
        return str(offline_brain(messages, None))

    assert answer("Can a person be deprived of life or liberty?") == (
        "No person shall be deprived of his life or liberty [1]."
    )
    assert answer("How do equality and liberty differ?").count("[") == 2
    assert "don't know" in answer("Is a person in Odisha punished twice?")  # never mentioned


def test_offline_brain_routes_and_plans() -> None:
    route = offline_brain(
        [Message("system", "TASK: route"), Message("user", "QUESTION:\nhi")], None
    )
    assert isinstance(route, RouteDecision) and route.route == "small_talk"
    plan = offline_brain(
        [Message("system", "TASK: plan"), Message("user", "QUESTION:\nArticle 14 and Article 21")],
        None,
    )
    assert isinstance(plan, Plan) and plan.sub_queries == ["Article 14", "Article 21"]


# --- streaming in the provider layer ----------------------------------------------


async def test_fake_stream_yields_words_and_records_usage() -> None:
    from strata.providers.usage import usage_scope

    llm = FakeLLM(handler=lambda _m, _s: "one two three")
    with usage_scope() as ledger:
        parts = [p async for p in llm.stream([Message("user", "x")])]
    assert parts == ["one", " two", " three"]
    assert [c.kind for c in ledger.calls] == ["stream"]


async def test_stream_retries_only_before_first_token() -> None:
    from collections.abc import AsyncIterator

    from strata.providers.types import ProviderError, Usage

    class Flaky(FakeLLM):
        def __init__(self, fail_after: int) -> None:
            super().__init__(max_retries=3)
            self.fail_after = fail_after
            self.attempts = 0

        async def _stream(self, *_: Any, **__: Any) -> AsyncIterator[str | Usage]:
            self.attempts += 1
            for i in range(3):
                if i == self.fail_after and self.attempts == 1:
                    raise ProviderError("flaky", "503", transient=True)
                yield f"t{i}"

    before = Flaky(fail_after=0)
    assert [p async for p in before.stream([])] == ["t0", "t1", "t2"]
    assert before.attempts == 2

    after = Flaky(fail_after=2)
    got: list[str] = []
    with pytest.raises(ProviderError):
        async for p in after.stream([]):
            got.append(p)
    assert got == ["t0", "t1"] and after.attempts == 1


def test_offline_brain_resolves_what_about_from_the_conversation() -> None:
    def standalone(question: str, history: str) -> str:
        user = f"CONVERSATION SO FAR:\n{history}\n\nQUESTION:\n{question}"
        messages = [Message("system", "TASK: route"), Message("user", user)]
        decision = offline_brain(messages, RouteDecision)
        assert isinstance(decision, RouteDecision)
        return decision.standalone_question

    history = " | Q: At what age do Supreme Court judges retire?"
    wanted = "At what age do High Court judges retire?"
    assert standalone("What about for High Court judges?", history) == wanted
    assert standalone("How about High Court judges?", history + " | Q: What about it?") == wanted
    assert standalone(
        "What about the Vice-President?", " | Q: How long is the President's term?"
    ) == ("How long is the Vice-President's term?")
    assert standalone("What about pensions?", history) == (
        "At what age do Supreme Court judges retire, pensions?"
    )
    assert standalone("Who elects the President?", history) == "Who elects the President?"
