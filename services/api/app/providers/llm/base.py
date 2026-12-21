"""Language model interface.

To add a provider, implement `LLMProvider` and return it from `providers/factory.py`.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from pydantic import BaseModel

Role = Literal["documents", "plan", "interviewer", "planner", "evaluator", "report"]


@dataclass(frozen=True)
class LLMRequest:
    role: Role
    system: str
    user: str
    max_output_tokens: int
    temperature: float | None = None
    # Structured facts behind the prompt. Real providers ignore this; the mock uses it.
    context: dict[str, Any] = field(default_factory=dict)

    def estimated_tokens(self) -> int:
        """Rough size of the request plus a typical reply, for rate-limit bookkeeping."""
        return (len(self.system) + len(self.user)) // 4 + self.max_output_tokens // 2


@dataclass(frozen=True)
class Usage:
    prompt_tokens: int = 0
    completion_tokens: int = 0

    @property
    def total(self) -> int:
        return self.prompt_tokens + self.completion_tokens


@dataclass(frozen=True)
class LLMResult:
    text: str
    usage: Usage


@dataclass
class TextStream:
    """Text deltas, with token usage available once the stream is exhausted."""

    deltas: AsyncGenerator[str]
    usage: Usage = field(default_factory=Usage)


class LLMProvider(Protocol):
    async def complete_json(self, model: str, request: LLMRequest, schema: type[BaseModel]) -> LLMResult: ...

    async def stream_text(self, model: str, request: LLMRequest) -> TextStream: ...

    async def close(self) -> None: ...
