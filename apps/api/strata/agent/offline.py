"""A deterministic, rule-based stand-in for the LLM, used with LLM_PROVIDER=fake.

It answers each agent prompt (identified by its `TASK:` line) with simple
heuristics: greetings are small talk, "X and Y" questions are complex,
answers are extracted sentences from the top passages with citations, and
the critic checks word overlap between each claim and its cited passage.

It exists so the whole product (UI, streaming timeline, MCP tools, tests)
runs end to end with no API key. It is not used for any reported number.
"""

from __future__ import annotations

import re

from pydantic import BaseModel

from strata.agent.schemas import (
    ABSTAIN_ANSWER,
    ClaimVerdict,
    Critique,
    Plan,
    RouteDecision,
    SpokenCheck,
    SpokenDraft,
    SpokenDraftSentence,
)
from strata.ingestion.chunkers import split_sentences
from strata.providers.types import Message
from strata.retrieval.terms import numbered_references

_GREETING = re.compile(
    r"^\s*(hi|hello|hey|thanks|thank you|good (morning|evening)|who are you)\b", re.I
)
_COMPLEX = re.compile(r"\b(and|compare|versus|vs\.?|difference between|both)\b", re.I)
_COMPARISON = re.compile(r"\b(compar\w*|versus|vs\.?|differ\w*|both)\b", re.I)
# A capitalised word or acronym that doesn't open the question.
_NAME = re.compile(r"(?<=\s)[A-Z][A-Za-z]{2,}")
_WORD = re.compile(r"[a-z0-9]+")
_STOP_WORDS = (
    "a an the of to in on for and or is are was were be by with as at from that this it "
    "what which who how does do did shall may can about under any"
)
_STOP = frozenset(_STOP_WORDS.split())


def _section(text: str, label: str) -> str:
    match = re.search(rf"{label}:\n(.*?)(?:\n\n[A-Z][A-Z ]+:\n|\Z)", text, re.S)
    return match.group(1).strip() if match else ""


def _content_words(text: str) -> set[str]:
    return {
        w for w in _WORD.findall(text.lower()) if w not in _STOP and (len(w) > 2 or w.isdigit())
    }


def _passages(context: str) -> dict[int, tuple[str, str]]:
    """{number: (header, text)} from the numbered CONTEXT block."""
    passages: dict[int, tuple[str, str]] = {}
    for block in re.split(r"\n\n(?=\[\d+\] )", context):
        match = re.match(r"\[(\d+)\] ([^\n]*)\n(.*)", block, re.S)
        if match:
            passages[int(match.group(1))] = (match.group(2), match.group(3).strip())
    return passages


_FOLLOW_UP = re.compile(r"^\s*(?:and\s+)?(?:what|how)\s+about\s+(?:for\s+)?(.+?)[\s?.]*$", re.I)
_NAME_PHRASE = re.compile(r"[A-Z][\w-]*(?: [A-Z][\w-]*)*")


def _standalone(question: str, history: str) -> str:
    """ "What about High Court judges?" after "At what age do Supreme Court judges
    retire?" asks the same of another court, so swap the name that differs.
    Rules can't resolve other references; those questions stay as they are."""
    follow_up = _FOLLOW_UP.match(question)
    earlier = [q.strip() for q in re.findall(r"\| Q: ([^|]+)", history)]
    earlier = [q for q in earlier if not _FOLLOW_UP.match(q)]
    if not follow_up or not earlier:
        return question
    topic = follow_up.group(1)
    previous: str = earlier[-1]
    new = _NAME_PHRASE.search(topic)
    # The question's opening word is capitalised without being a name.
    old_names = _NAME_PHRASE.findall(previous, len(previous.split(" ", 1)[0]))
    if new and old_names:
        kind = new.group().split()[-1]  # another "... Court", if there is one
        old = next((n for n in old_names if n.split()[-1] == kind), old_names[0])
        return previous.replace(old, new.group())
    return f"{previous.rstrip('?. ')}, {topic}?"


def _route(question: str) -> RouteDecision:
    if _GREETING.match(question):
        return RouteDecision(route="small_talk", standalone_question=question)
    route = "complex" if _COMPLEX.search(question) else "lookup"
    return RouteDecision(route=route, standalone_question=question)


def _plan(question: str) -> Plan:
    parts = re.split(r",|\band\b|\bversus\b|\bvs\.?", question, flags=re.I)
    queries = [p.strip(" ?.") for p in parts if len(p.strip(" ?.")) > 3]
    return Plan(sub_queries=queries[:4] or [question])


def _answer(question: str, context: str) -> str:
    passages = _passages(context)
    wanted = _content_words(question)
    refs = numbered_references(question)
    # Passages that never mention a name in the question can't answer it.
    if any(name.lower().rstrip("s") not in context.lower() for name in _NAME.findall(question)):
        return ABSTAIN_ANSWER
    # A second quote helps a comparison. Otherwise it is usually beside the point.
    limit = 2 if len(refs) > 1 or _COMPARISON.search(question) else 1
    picked = []
    for number, (header, text) in passages.items():
        if refs and not refs.intersection(numbered_references(header)):
            continue
        # Bracketed sentences are the editors' notes on amendments.
        sentences = [s for s in split_sentences(text) if not s.startswith("[")] or [text]
        # What the heading already says ("Supreme Court") doesn't tell sentences apart.
        specific = wanted - _content_words(header)
        words = {s: _content_words(s) for s in sentences}
        best = max(sentences, key=lambda s: (len(words[s] & specific), len(words[s] & wanted)))
        # Relevant if the question matches the passage's text or its heading
        # ("Article 21"), the way a reader would scan the context.
        if _content_words(header + " " + best) & wanted:
            picked.append(f"{best.rstrip().rstrip('.;:')} [{number}].")
        if len(picked) == limit:
            break
    return " ".join(picked) if picked else ABSTAIN_ANSWER


def _critique(answer: str, context: str) -> Critique:
    if "don't know based on these documents" in answer:
        return Critique(claims=[], refined_query=None)
    passages = _passages(context)
    claims = []
    for sentence in split_sentences(answer):
        cited = [int(n) for n in re.findall(r"\[(\d+)\]", sentence)]
        words = _content_words(re.sub(r"\[\d+\]", "", sentence))
        cited_text = " ".join(" ".join(passages.get(n, ("", ""))) for n in cited)
        support = _content_words(cited_text)
        supported = bool(words) and len(words & support) / len(words) >= 0.6
        claims.append(ClaimVerdict(claim=sentence, supported=supported, citations=cited))
    return Critique(claims=claims, refined_query=None)


def _spoken_draft(answer: str) -> SpokenDraft:
    """The answer's own cited sentences: extraction can't add anything."""
    sentences = []
    for sentence in split_sentences(answer):
        cited = [int(n) for n in re.findall(r"\[(\d+)\]", sentence)]
        text = re.sub(r"\s*\[\d+\]", "", sentence)
        sentences.append(SpokenDraftSentence(text=text, citations=cited))
    return SpokenDraft(sentences=sentences[:3])


def _spoken_check(sentences: str, context: str) -> SpokenCheck:
    passages = _passages(context)
    verdicts = []
    for line in re.split(r"\n(?=\d+\. )", sentences):
        text, _, cites = line.rpartition(" (cites ")
        words = _content_words(re.sub(r"^\d+\. ", "", text))
        cited = [int(n) for n in re.findall(r"\d+", cites)]
        support = _content_words(" ".join(" ".join(passages.get(n, ("", ""))) for n in cited))
        verdicts.append(bool(words) and len(words & support) / len(words) >= 0.6)
    return SpokenCheck(supported=verdicts)


def offline_brain(messages: list[Message], schema: type[BaseModel] | None) -> str | BaseModel:
    system = next((m.content for m in messages if m.role == "system"), "")
    user = next((m.content for m in reversed(messages) if m.role == "user"), "")
    task = system.split("\n", 1)[0].removeprefix("TASK:").strip()
    question = _section(user, "QUESTION") or user

    if task == "route":
        return _route(_standalone(question, _section(user, "CONVERSATION SO FAR")))
    if task == "plan":
        return _plan(question)
    if task == "answer":
        return _answer(question, _section(user, "CONTEXT"))
    if task == "critique":
        return _critique(_section(user, "ANSWER"), _section(user, "CONTEXT"))
    if task == "spoken_draft":
        return _spoken_draft(_section(user, "ANSWER"))
    if task == "spoken_check":
        return _spoken_check(_section(user, "SENTENCES"), _section(user, "CONTEXT"))
    if task == "small_talk":
        return "Hi! I'm Strata. Ask me anything about the documents in this collection."
    if task == "summarize":
        return f"{_section(user, 'PREVIOUS SUMMARY')} | Q: {_section(user, 'USER')[:200]}"[-1500:]
    if schema is not None:
        return schema.model_validate({})
    return f"[offline] {question[:200]}"
