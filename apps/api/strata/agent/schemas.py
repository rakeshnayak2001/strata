"""Structured outputs of the agent's LLM steps, and the answer it returns.

Router, planner and critic return these Pydantic models through
`LLMProvider.structured`, so every branch decision in the graph is made on
validated data, never on parsing free text.
"""

from __future__ import annotations

import uuid
from typing import Literal

from pydantic import BaseModel, Field

Route = Literal["small_talk", "lookup", "complex"]


class RouteDecision(BaseModel):
    route: Route = Field(
        description="small_talk: greetings/chit-chat, no documents needed. "
        "lookup: one fact or passage. complex: several facts, comparisons, multi-part."
    )
    standalone_question: str = Field(
        description="The question rewritten to make sense without the conversation, "
        "e.g. 'what about Article 14?' -> 'What does Article 14 say?'"
    )


class Plan(BaseModel):
    sub_queries: list[str] = Field(
        min_length=1,
        max_length=4,
        description="Short, self-contained search queries that together cover the question.",
    )


class ClaimVerdict(BaseModel):
    claim: str
    supported: bool = Field(description="Is this claim fully supported by the cited passages?")
    citations: list[int] = Field(default_factory=list)


class Critique(BaseModel):
    claims: list[ClaimVerdict] = Field(default_factory=list)
    refined_query: str | None = Field(
        None,
        description="If claims are unsupported because context is missing, a better search "
        "query to find it. Null if the documents seem not to contain the answer.",
    )


class SpokenDraftSentence(BaseModel):
    text: str = Field(description="One plain sentence, without citation markers")
    citations: list[int] = Field(description="Numbers of the citations that support it")


class SpokenDraft(BaseModel):
    sentences: list[SpokenDraftSentence] = Field(min_length=1, max_length=4)


class SpokenCheck(BaseModel):
    supported: list[bool] = Field(description="One verdict per sentence, in order")


class Citation(BaseModel):
    number: int
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    document_title: str
    heading_path: list[str]
    page_start: int | None
    page_end: int | None
    source_uri: str | None
    snippet: str


AnswerStatus = Literal["answered", "abstained", "small_talk"]


class AgentAnswer(BaseModel):
    answer: str
    status: AnswerStatus
    citations: list[Citation]
    grounded: bool | None  # None for small talk (nothing to ground)
    groundedness: float | None  # supported claims / all claims
    route: Route
    sub_queries: list[str]
    attempts: int  # retrieval rounds (1, or 2 after a critic-driven refinement)
    conversation_id: uuid.UUID
    query_id: uuid.UUID | None = None
    latency_ms: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    degraded: list[str] = Field(default_factory=list)
    # Served from the semantic cache: the question it matched, no LLM calls made.
    cache_hit: bool = False
    cached_question: str | None = None
    trace_id: uuid.UUID | None = None


ABSTAIN_ANSWER = "I don't know based on these documents."
