from __future__ import annotations

import math

import pytest
from pydantic import BaseModel

from strata.config import Settings
from strata.providers import base as base_module
from strata.providers.base import EmbeddingProvider, LLMProvider
from strata.providers.embeddings.local import HashEmbeddings
from strata.providers.errors import to_provider_error
from strata.providers.factory import build_embeddings, build_llm, resolve_embedding_provider
from strata.providers.llm.fake import FakeLLM
from strata.providers.llm.fallback import FallbackLLM
from strata.providers.pricing import cost_usd
from strata.providers.types import (
    Completion,
    EmbeddingResult,
    EmbedKind,
    Message,
    ProviderError,
    Usage,
)
from strata.providers.usage import usage_label, usage_scope


@pytest.fixture(autouse=True)
def no_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the real retry logic but skip the sleeps."""
    from tenacity import wait_none

    monkeypatch.setattr(base_module, "wait_exponential_jitter", lambda **_: wait_none())


class Verdict(BaseModel):
    grounded: bool
    reason: str


class FlakyLLM(LLMProvider):
    """Fails `failures` times with the given error, then succeeds."""

    name = "flaky"

    def __init__(self, failures: int, transient: bool) -> None:
        super().__init__("fake-llm", max_retries=3)
        self.failures = failures
        self.transient = transient
        self.attempts = 0

    async def _complete(
        self, messages: list[Message], *, temperature: float, max_tokens: int
    ) -> Completion:
        self.attempts += 1
        if self.attempts <= self.failures:
            raise ProviderError(self.name, "boom", transient=self.transient)
        return Completion("ok", Usage(10, 5), self.model)

    async def _structured(
        self, messages: list[Message], schema: type[BaseModel], *, max_tokens: int
    ) -> tuple[str, Usage]:
        raise NotImplementedError


# --- retries -----------------------------------------------------------------


async def test_transient_errors_are_retried() -> None:
    llm = FlakyLLM(failures=2, transient=True)
    result = await llm.complete([Message("user", "hi")])
    assert result.text == "ok"
    assert llm.attempts == 3


async def test_retries_give_up_after_max_attempts() -> None:
    llm = FlakyLLM(failures=5, transient=True)
    with pytest.raises(ProviderError):
        await llm.complete([Message("user", "hi")])
    assert llm.attempts == 3


async def test_permanent_errors_are_not_retried() -> None:
    llm = FlakyLLM(failures=1, transient=False)
    with pytest.raises(ProviderError):
        await llm.complete([Message("user", "hi")])
    assert llm.attempts == 1


@pytest.mark.parametrize(
    ("status", "transient"), [(429, True), (503, True), (400, False), (401, False)]
)
def test_status_codes_classified(status: int, transient: bool) -> None:
    class SdkError(Exception):
        status_code = status

    assert to_provider_error("x", SdkError()).transient is transient


def test_timeouts_classified_as_transient() -> None:
    class APITimeoutError(Exception):
        pass

    assert to_provider_error("x", APITimeoutError()).transient


# --- structured output ---------------------------------------------------------


async def test_structured_output_is_validated() -> None:
    llm = FakeLLM(handler=lambda _m, _s: Verdict(grounded=True, reason="cited"))
    result = await llm.structured([Message("user", "check")], Verdict)
    assert result.value == Verdict(grounded=True, reason="cited")


async def test_structured_output_repairs_invalid_json_once() -> None:
    replies = iter(['{"grounded": "maybe"}', '```json\n{"grounded": false, "reason": "x"}\n```'])
    llm = FakeLLM(handler=lambda _m, _s: next(replies))
    result = await llm.structured([Message("user", "check")], Verdict)
    assert result.value.grounded is False
    # The repair turn shows the model its bad output and the validation error.
    repair = llm.calls[1]
    assert repair[-2] == Message("assistant", '{"grounded": "maybe"}')
    assert "did not match the schema" in repair[-1].content


async def test_structured_output_fails_after_repair() -> None:
    llm = FakeLLM(handler=lambda _m, _s: "not json")
    with pytest.raises(ProviderError, match="did not match Verdict"):
        await llm.structured([Message("user", "check")], Verdict)


# --- usage & cost --------------------------------------------------------------


async def test_usage_scope_collects_calls_with_labels() -> None:
    llm = FakeLLM()
    with usage_scope() as ledger:
        with usage_label("router"):
            await llm.complete([Message("user", "a" * 400)])
        await llm.complete([Message("user", "b")])
    assert [c.label for c in ledger.calls] == ["router", None]
    assert ledger.usage.input_tokens == 100
    assert all(c.latency_ms >= 0 for c in ledger.calls)


async def test_calls_outside_a_scope_are_not_collected() -> None:
    with usage_scope() as ledger:
        pass
    await FakeLLM().complete([Message("user", "x")])
    assert ledger.calls == []


def test_cost_uses_price_table() -> None:
    cost = cost_usd("gemini-2.5-flash", Usage(1_000_000, 100_000))
    assert cost == pytest.approx(0.30 + 0.25)


def test_unknown_model_costs_zero() -> None:
    assert cost_usd("some-new-model", Usage(1000, 1000)) == 0.0


# --- fallback ------------------------------------------------------------------


async def test_fallback_used_when_primary_fails() -> None:
    primary = FlakyLLM(failures=10, transient=False)
    llm = FallbackLLM(primary, FakeLLM(handler=lambda _m, _s: "from secondary"))
    result = await llm.complete([Message("user", "hi")])
    assert result.text == "from secondary"


async def test_fallback_not_used_when_primary_succeeds() -> None:
    secondary = FakeLLM()
    llm = FallbackLLM(FlakyLLM(failures=0, transient=False), secondary)
    assert (await llm.complete([Message("user", "hi")])).text == "ok"
    assert secondary.calls == []


# --- embeddings ----------------------------------------------------------------


def _cos(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


async def test_hash_embeddings_are_normalised_and_deterministic() -> None:
    emb = HashEmbeddings()
    first = (await emb.embed(["The Reserve Bank of India"])).vectors[0]
    again = (await emb.embed(["The Reserve Bank of India"])).vectors[0]
    assert len(first) == 768
    assert math.isclose(math.sqrt(sum(x * x for x in first)), 1.0)
    assert first == again


async def test_hash_embeddings_reflect_word_overlap() -> None:
    emb = HashEmbeddings()
    q, near, far = (
        await emb.embed(
            ["fundamental rights of citizens", "citizens have fundamental rights", "repo rate"]
        )
    ).vectors
    assert _cos(q, near) > _cos(q, far)


class CountingEmbeddings(EmbeddingProvider):
    name = "counting"

    def __init__(self, dim_out: int = 768) -> None:
        super().__init__("fake-embedding", batch_size=3)
        self.batches: list[int] = []
        self.dim_out = dim_out

    async def _embed(self, texts: list[str], kind: EmbedKind) -> EmbeddingResult:
        self.batches.append(len(texts))
        return EmbeddingResult([[1.0] * self.dim_out for _ in texts], Usage(len(texts), 0))


async def test_embeddings_are_batched_in_order() -> None:
    emb = CountingEmbeddings()
    result = await emb.embed([str(i) for i in range(7)])
    assert emb.batches == [3, 3, 1]
    assert len(result.vectors) == 7
    assert result.usage.input_tokens == 7


async def test_wrong_dimension_is_rejected() -> None:
    with pytest.raises(ProviderError, match="expected 768-dim"):
        await CountingEmbeddings(dim_out=384).embed(["x"])


async def test_empty_input_makes_no_calls() -> None:
    emb = CountingEmbeddings()
    assert (await emb.embed([])).vectors == []
    assert emb.batches == []


# --- factory -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("llm", "expected"),
    [("gemini", "gemini"), ("openai", "openai"), ("groq", "local"), ("anthropic", "local")],
)
def test_embedding_provider_follows_llm(llm: str, expected: str) -> None:
    settings = Settings(llm_provider=llm, embedding_provider=None)
    assert resolve_embedding_provider(settings) == expected


def test_missing_api_key_is_a_clear_error() -> None:
    settings = Settings(llm_provider="groq", groq_api_key=None)
    with pytest.raises(ProviderError, match="GROQ_API_KEY is not set"):
        build_llm(settings)


def test_providers_build_with_keys() -> None:
    settings = Settings(
        llm_provider="anthropic",
        anthropic_api_key="test",
        embedding_provider="openai",
        openai_api_key="test",
    )
    assert build_llm(settings).model == "claude-opus-5-5"
    assert build_embeddings(settings).model == "text-embedding-3-small"
