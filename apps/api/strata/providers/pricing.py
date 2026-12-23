"""List prices in USD per 1M tokens, used to put a cost on every call.

Prices change; this table records list prices for paid tiers as of the date
below (free tiers are still reported at list price so numbers stay comparable
across providers). Override or extend it without a code change by setting
`PRICING_OVERRIDES` to JSON, e.g. `{"my-model": [0.5, 1.5]}`.

Last reviewed: 2026-11. Verify against each provider's pricing page before
quoting cost numbers.
"""

from __future__ import annotations

import json
import logging
import os
from functools import lru_cache

from strata.providers.types import Usage

logger = logging.getLogger(__name__)

# model -> (input $/1M, output $/1M)
_PRICES: dict[str, tuple[float, float]] = {
    # Google
    "gemini-2.5-flash": (0.30, 2.50),
    "gemini-2.5-flash-lite": (0.10, 0.40),
    "gemini-embedding-001": (0.15, 0.0),
    # Groq
    "llama-3.3-70b-versatile": (0.59, 0.79),
    "llama-3.1-8b-instant": (0.05, 0.08),
    # OpenAI
    "gpt-4.1-mini": (0.40, 1.60),
    "text-embedding-3-small": (0.02, 0.0),
    # Anthropic
    "claude-opus-5-5": (4.00, 20.00),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-haiku-5-5": (0.10, 0.50),
    # Local / test models cost nothing.
    "BAAI/bge-base-en-v1.5": (0.0, 0.0),
    "Xenova/bge-base-en-v1.5": (0.0, 0.0),
    "fake-llm": (0.0, 0.0),
    "fake-embedding": (0.0, 0.0),
}


@lru_cache
def _table() -> dict[str, tuple[float, float]]:
    table = dict(_PRICES)
    raw = os.environ.get("PRICING_OVERRIDES")
    if raw:
        for model, (inp, out) in json.loads(raw).items():
            table[model] = (float(inp), float(out))
    return table


def cost_usd(model: str, usage: Usage) -> float:
    price = _table().get(model)
    if price is None:
        logger.warning("No price for model %r; recording cost as 0", model)
        return 0.0
    inp, out = price
    return (usage.input_tokens * inp + usage.output_tokens * out) / 1_000_000
