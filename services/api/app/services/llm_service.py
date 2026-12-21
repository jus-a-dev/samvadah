"""Routes language model calls: picks a model, respects limits, validates output, records usage."""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import AsyncGenerator
from contextlib import aclosing
from datetime import UTC, datetime, timedelta

from pydantic import BaseModel, ValidationError
from sqlalchemy import func, select

from app.config import Settings
from app.db.models import LlmUsage
from app.db.session import SessionFactory
from app.providers.errors import InvalidOutputError, ProviderError, QuotaExceededError
from app.providers.llm.base import LLMProvider, LLMRequest, Role, Usage
from app.providers.llm.limiter import QuotaStatus, RateLimiter

logger = logging.getLogger(__name__)

SHORT_BLOCK_SECONDS = 20.0
DAILY_BLOCK_SECONDS = 900.0


class LLMService:
    def __init__(
        self, provider: LLMProvider, limiter: RateLimiter, sessions: SessionFactory, settings: Settings
    ) -> None:
        self._provider = provider
        self._limiter = limiter
        self._sessions = sessions
        self._settings = settings

    async def load_usage(self) -> None:
        """Restore the last day's usage so a restart does not forget what was already spent."""
        since = datetime.now(UTC) - timedelta(days=1)
        async with self._sessions() as db:
            rows = await db.execute(
                select(
                    LlmUsage.model,
                    func.extract("epoch", LlmUsage.created_at),
                    LlmUsage.prompt_tokens + LlmUsage.completion_tokens,
                ).where(LlmUsage.created_at > since)
            )
            by_model: dict[str, list[tuple[float, int]]] = {}
            for model, at, tokens in rows:
                by_model.setdefault(model, []).append((float(at), int(tokens)))
        for model, calls in by_model.items():
            self._limiter.seed(model, calls)

    def models_for(self, role: Role) -> list[str]:
        """Preferred model first, then the other one as backup."""
        primary, fast = self._settings.llm_model_primary, self._settings.llm_model_fast
        order = [fast, primary] if role == "interviewer" else [primary, fast]
        return list(dict.fromkeys(order))

    def quota(self) -> list[QuotaStatus]:
        models = dict.fromkeys((self._settings.llm_model_primary, self._settings.llm_model_fast))
        return [self._limiter.status(model) for model in models]

    async def structured[T: BaseModel](
        self, request: LLMRequest, schema: type[T], *, session_id: uuid.UUID | None = None
    ) -> tuple[T, str]:
        """Return validated output and the model that produced it.

        Each model gets two tries for invalid output; limits and outages move on to the next one.
        """
        last_error: ProviderError | None = None
        for model in self.models_for(request.role):
            for _ in range(2):
                try:
                    result = await self._call_json(model, request, schema, session_id)
                    return result, model
                except InvalidOutputError as error:
                    last_error = error
                    logger.warning("%s returned invalid %s output", model, request.role)
                except ProviderError as error:
                    last_error = error
                    logger.warning("%s unavailable for %s: %s", model, request.role, error)
                    break
        assert last_error is not None
        raise last_error

    async def _call_json[T: BaseModel](
        self, model: str, request: LLMRequest, schema: type[T], session_id: uuid.UUID | None
    ) -> T:
        reservation = await self._limiter.acquire(
            model, request.estimated_tokens(), max_wait=self._settings.llm_max_wait_seconds
        )
        started = time.perf_counter()
        try:
            result = await self._provider.complete_json(model, request, schema)
        except ProviderError as error:
            self._after_failure(model, error)
            raise
        self._limiter.settle(reservation, result.usage.total)
        await self._record(model, request.role, result.usage, started, session_id)
        try:
            return schema.model_validate_json(result.text)
        except ValidationError as error:
            raise InvalidOutputError(f"{schema.__name__} failed validation") from error

    async def stream(
        self, request: LLMRequest, *, session_id: uuid.UUID | None = None
    ) -> AsyncGenerator[str]:
        """Yield text deltas. Falls back to the other model only before any text was produced."""
        last_error: ProviderError | None = None
        for model in self.models_for(request.role):
            produced = False
            try:
                reservation = await self._limiter.acquire(
                    model, request.estimated_tokens(), max_wait=self._settings.llm_max_wait_seconds
                )
                started = time.perf_counter()
                stream = await self._provider.stream_text(model, request)
                try:
                    async with aclosing(stream.deltas) as deltas:
                        async for delta in deltas:
                            produced = True
                            yield delta
                finally:
                    # A caller that stops early never receives the usage figures; keep the estimate.
                    if stream.usage.total:
                        self._limiter.settle(reservation, stream.usage.total)
                    usage = stream.usage if stream.usage.total else Usage(request.estimated_tokens(), 0)
                    await self._record(model, request.role, usage, started, session_id)
                return
            except ProviderError as error:
                self._after_failure(model, error)
                last_error = error
                logger.warning("%s unavailable for %s: %s", model, request.role, error)
                if produced:
                    raise
        assert last_error is not None
        raise last_error

    def _after_failure(self, model: str, error: ProviderError) -> None:
        if isinstance(error, QuotaExceededError):
            fallback = DAILY_BLOCK_SECONDS if error.daily else SHORT_BLOCK_SECONDS
            self._limiter.block(model, error.retry_after or fallback)

    async def _record(
        self, model: str, role: Role, usage: Usage, started: float, session_id: uuid.UUID | None
    ) -> None:
        async with self._sessions() as db:
            db.add(
                LlmUsage(
                    session_id=session_id,
                    model=model,
                    role=role,
                    prompt_tokens=usage.prompt_tokens,
                    completion_tokens=usage.completion_tokens,
                    latency_ms=int((time.perf_counter() - started) * 1000),
                )
            )
            await db.commit()

    async def close(self) -> None:
        await self._provider.close()
