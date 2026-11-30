"""Provider-neutral request/response types.

Every provider maps its SDK's shapes onto these, so the rest of Strata never
imports a vendor SDK.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Generic, Literal, TypeVar

from pydantic import BaseModel

Role = Literal["system", "user", "assistant"]
EmbedKind = Literal["document", "query"]

T = TypeVar("T", bound=BaseModel)


@dataclass(frozen=True, slots=True)
class Message:
    role: Role
    content: str


@dataclass(frozen=True, slots=True)
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0

    def __add__(self, other: Usage) -> Usage:
        return Usage(
            self.input_tokens + other.input_tokens, self.output_tokens + other.output_tokens
        )


@dataclass(frozen=True, slots=True)
class Completion:
    text: str
    usage: Usage
    model: str


@dataclass(frozen=True, slots=True)
class StructuredCompletion(Generic[T]):
    value: T
    usage: Usage
    model: str


@dataclass(slots=True)
class EmbeddingResult:
    vectors: list[list[float]]
    usage: Usage = field(default_factory=Usage)
    model: str = ""


class ProviderError(Exception):
    """Raised by providers. `transient` errors (429, 5xx, timeouts) are retried."""

    def __init__(self, provider: str, message: str, *, transient: bool = False) -> None:
        super().__init__(f"[{provider}] {message}")
        self.provider = provider
        self.transient = transient


def split_system(messages: list[Message]) -> tuple[str | None, list[Message]]:
    """Most chat APIs take the system prompt separately from the turn list."""
    system = "\n\n".join(m.content for m in messages if m.role == "system") or None
    return system, [m for m in messages if m.role != "system"]
