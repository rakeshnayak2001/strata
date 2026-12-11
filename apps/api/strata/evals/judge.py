"""LLM-as-judge for generation quality.

These prompts are deliberately separate from the agent's own critic
(`agent/prompts.py`): if the judge shared the critic's prompt, the agent
would be graded by the same rubric that already filtered its answers, and
faithfulness would look better than it is.

Three judgements per answered case:

- faithfulness:      share of the answer's claims supported by the retrieved
                     context (hallucination check; doesn't need a reference)
- answer relevance:  does the answer address the question (1-5, scaled 0-1)
- correctness:       does it agree with the reference answer
                     (correct=1, partial=0.5, incorrect=0)

Unanswerable cases need no judge: the right behaviour is an abstention.

Limitation: by default the judge is the same model family as the agent,
which tends to be lenient towards its own outputs. Use a stronger or
different judge model for numbers you want to defend (`--judge-model`).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, Field

from strata.providers.base import LLMProvider
from strata.providers.types import Message
from strata.providers.usage import usage_label
from strata.retrieval.types import RetrievedChunk

FAITHFULNESS = """TASK: judge_faithfulness
You are grading a retrieval-augmented answer for hallucinations.
Split the ANSWER into atomic factual claims (ignore citation markers like [1]).
For each claim decide whether the CONTEXT passages, taken together, state it
or directly imply it. Background knowledge does not count: if the passages
don't say it, it is unsupported, even if it is true."""

RELEVANCE = """TASK: judge_relevance
Rate how well the ANSWER addresses the QUESTION, ignoring whether it is correct.
5 = fully and directly answers it; 3 = partly answers or is padded with
unrelated material; 1 = does not answer it (off-topic or a refusal)."""

CORRECTNESS = """TASK: judge_correctness
Compare the ANSWER with the REFERENCE answer to the QUESTION.
- correct: states the same key facts as the reference (wording may differ; extra
  correct detail is fine).
- partial: some key facts match, but something important is missing or wrong.
- incorrect: contradicts the reference or misses its key facts."""


class JudgedClaim(BaseModel):
    claim: str
    supported: bool


class FaithfulnessVerdict(BaseModel):
    claims: list[JudgedClaim] = Field(default_factory=list)


class RelevanceVerdict(BaseModel):
    score: int = Field(ge=1, le=5)
    reason: str = ""


class CorrectnessVerdict(BaseModel):
    verdict: Literal["correct", "partial", "incorrect"]
    reason: str = ""


_CORRECTNESS_SCORE = {"correct": 1.0, "partial": 0.5, "incorrect": 0.0}


@dataclass(frozen=True, slots=True)
class Judgement:
    faithfulness: float | None
    answer_relevance: float
    correctness: float | None
    unsupported_claims: list[str]
    correctness_reason: str


def _context_block(context: Sequence[RetrievedChunk]) -> str:
    return "\n\n".join(
        f"[{i}] {' > '.join((c.document_title, *c.heading_path))}\n{c.content}"
        for i, c in enumerate(context, start=1)
    )


class Judge:
    def __init__(self, llm: LLMProvider) -> None:
        self.llm = llm

    async def faithfulness(
        self, answer: str, context: Sequence[RetrievedChunk]
    ) -> tuple[float | None, list[str]]:
        messages = [
            Message("system", FAITHFULNESS),
            Message("user", f"CONTEXT:\n{_context_block(context)}\n\nANSWER:\n{answer}"),
        ]
        verdict = (await self.llm.structured(messages, FaithfulnessVerdict, max_tokens=1500)).value
        if not verdict.claims:
            return None, []
        supported = sum(c.supported for c in verdict.claims)
        return supported / len(verdict.claims), [c.claim for c in verdict.claims if not c.supported]

    async def relevance(self, question: str, answer: str) -> float:
        messages = [
            Message("system", RELEVANCE),
            Message("user", f"QUESTION:\n{question}\n\nANSWER:\n{answer}"),
        ]
        verdict = (await self.llm.structured(messages, RelevanceVerdict, max_tokens=300)).value
        return (verdict.score - 1) / 4

    async def correctness(self, question: str, answer: str, reference: str) -> CorrectnessVerdict:
        messages = [
            Message("system", CORRECTNESS),
            Message(
                "user", f"QUESTION:\n{question}\n\nREFERENCE:\n{reference}\n\nANSWER:\n{answer}"
            ),
        ]
        return (await self.llm.structured(messages, CorrectnessVerdict, max_tokens=300)).value

    async def judge(
        self,
        question: str,
        answer: str,
        context: Sequence[RetrievedChunk],
        reference: str | None,
    ) -> Judgement:
        with usage_label("judge"):
            faithfulness, unsupported = await self.faithfulness(answer, context)
            relevance = await self.relevance(question, answer)
            correctness: float | None = None
            reason = ""
            if reference:
                verdict = await self.correctness(question, answer, reference)
                correctness, reason = _CORRECTNESS_SCORE[verdict.verdict], verdict.reason
        return Judgement(faithfulness, relevance, correctness, unsupported, reason)
