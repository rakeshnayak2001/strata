"""Prompts for each agent step.

Each prompt starts with a `TASK:` line and labels its inputs (`QUESTION:`,
`CONTEXT:`, ...). That makes them easy to read in traces, and lets the
offline brain (agent/offline.py) answer them deterministically.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from strata.providers.types import Message
from strata.retrieval.types import RetrievedChunk

ROUTER = """TASK: route
You route questions for a document question-answering assistant.
Classify the user's latest message:
- small_talk: greetings, thanks, or questions about the assistant itself.
- lookup: answerable from one fact or passage.
- complex: needs several facts, a comparison, or has several parts.
Also rewrite it as a standalone question, resolving references to the
conversation so far (pronouns, "what about ...", "and the second one?")."""

PLANNER = """TASK: plan
Break the question into 2-4 short search queries for a document search engine.
Each query must make sense on its own and target one fact. Together they must
cover everything the question asks. Prefer the documents' own vocabulary."""

GENERATOR = """TASK: answer
Answer the question using ONLY the numbered context passages.
Rules:
- Cite every factual sentence with the passage numbers it relies on, like [1] or [2][3].
- Never use outside knowledge. Never cite a passage that doesn't support the sentence.
- If the passages don't contain the answer, reply exactly: "I don't know based on these documents."
- Be concise and direct; quote exact wording for legal or numeric details."""

CRITIC = """TASK: critique
You check an answer for groundedness against the numbered context passages.
Split the answer into its factual claims. For each claim decide whether the
passages it cites (or any passage, if it cites none) fully support it. A claim
with any detail the passages don't state is NOT supported.
If some claims are unsupported because relevant information seems to be
missing from the context, propose `refined_query`: a better search query to
find it. If the answer is "I don't know based on these documents.", return no
claims and, if a different query could plausibly find the answer, a refined_query."""

SMALL_TALK = """TASK: small_talk
You are Strata, an assistant that answers questions about the user's documents
with cited sources. Reply briefly and warmly to the user's message, and invite
them to ask about their documents. Do not answer factual questions here."""

SUMMARIZE = """TASK: summarize
Update the running summary of a conversation between a user and a document
assistant. Keep the facts, entities and open threads needed to understand
follow-up questions. At most 120 words. Return only the summary."""

SPOKEN_DRAFT = """TASK: spoken_draft
Rewrite a checked, cited answer so it can be read aloud.
- Use 2 or 3 short sentences, 60 words in total. Put the direct answer first.
- Say only what the answer says. Add nothing, and keep every condition,
  exception, number and "shall" or "may" that changes the meaning.
- Each sentence must make sense on its own.
- List the citation numbers each sentence relies on in `citations`. Don't put
  markers, URLs, Markdown or the source's name in the text."""

SPOKEN_CHECK = """TASK: spoken_check
You check sentences that are about to be read aloud. For each one, decide
whether the numbered passages it cites fully support it. A sentence is NOT
supported if it adds a detail, drops a condition or exception that changes the
meaning, or turns "may" into "must". Return one verdict per sentence, in order."""


def format_context(chunks: Sequence[RetrievedChunk] | Mapping[int, RetrievedChunk]) -> str:
    """Number passages from 1, or by their existing citation numbers."""
    numbered = chunks.items() if isinstance(chunks, Mapping) else enumerate(chunks, start=1)
    blocks = []
    for i, chunk in numbered:
        where = " > ".join((chunk.document_title, *chunk.heading_path))
        if chunk.page_start:
            where += f" (p. {chunk.page_start})"
        blocks.append(f"[{i}] {where}\n{chunk.content}")
    return "\n\n".join(blocks)


def _with_history(summary: str | None, body: str) -> str:
    history = f"CONVERSATION SO FAR:\n{summary}\n\n" if summary else ""
    return history + body


def router_messages(question: str, summary: str | None) -> list[Message]:
    return [
        Message("system", ROUTER),
        Message("user", _with_history(summary, f"QUESTION:\n{question}")),
    ]


def planner_messages(question: str) -> list[Message]:
    return [Message("system", PLANNER), Message("user", f"QUESTION:\n{question}")]


def generator_messages(question: str, chunks: Sequence[RetrievedChunk]) -> list[Message]:
    body = f"CONTEXT:\n{format_context(chunks)}\n\nQUESTION:\n{question}"
    return [Message("system", GENERATOR), Message("user", body)]


def critic_messages(question: str, answer: str, chunks: Sequence[RetrievedChunk]) -> list[Message]:
    body = f"CONTEXT:\n{format_context(chunks)}\n\nQUESTION:\n{question}\n\nANSWER:\n{answer}"
    return [Message("system", CRITIC), Message("user", body)]


def small_talk_messages(question: str, summary: str | None) -> list[Message]:
    return [Message("system", SMALL_TALK), Message("user", _with_history(summary, question))]


def summarize_messages(summary: str | None, question: str, answer: str) -> list[Message]:
    body = f"PREVIOUS SUMMARY:\n{summary or '(none)'}\n\nUSER:\n{question}\n\nASSISTANT:\n{answer}"
    return [Message("system", SUMMARIZE), Message("user", body)]


def spoken_draft_messages(question: str, answer: str) -> list[Message]:
    return [
        Message("system", SPOKEN_DRAFT),
        Message("user", f"QUESTION:\n{question}\n\nANSWER:\n{answer}"),
    ]


def spoken_check_messages(
    sentences: Sequence[tuple[str, list[int]]], passages: Mapping[int, RetrievedChunk]
) -> list[Message]:
    cited = sorted({n for _, numbers in sentences for n in numbers})
    context = format_context({n: passages[n] for n in cited})
    listed = "\n".join(
        f"{i}. {text} (cites {', '.join(map(str, numbers))})"
        for i, (text, numbers) in enumerate(sentences, start=1)
    )
    body = f"CONTEXT:\n{context}\n\nSENTENCES:\n{listed}"
    return [Message("system", SPOKEN_CHECK), Message("user", body)]
