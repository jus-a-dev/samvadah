"""Keeps calls inside per-model request and token limits.

The free plan allows few calls per minute and per day, so running out is an expected
state, not an exception. The limiter waits for short windows to clear and reports
exhausted daily limits immediately, so the caller can switch model.
"""

from __future__ import annotations

import asyncio
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field

from app.providers.errors import QuotaExceededError

MINUTE = 60.0
DAY = 86_400.0


@dataclass(frozen=True)
class Limits:
    requests_per_minute: int = 0
    requests_per_day: int = 0
    tokens_per_minute: int = 0
    tokens_per_day: int = 0


@dataclass
class _Call:
    at: float
    tokens: int


@dataclass
class _ModelWindow:
    calls: deque[_Call] = field(default_factory=deque)
    blocked_until: float = 0.0
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


@dataclass(frozen=True)
class QuotaStatus:
    model: str
    requests_left_today: int | None
    tokens_left_today: int | None


class RateLimiter:
    def __init__(self, limits: Limits, *, clock: Callable[[], float] = time.time) -> None:
        self._limits = limits
        self._clock = clock
        self._models: dict[str, _ModelWindow] = {}

    def seed(self, model: str, calls: list[tuple[float, int]]) -> None:
        """Load calls made before a restart so daily limits survive it."""
        window = self._window(model)
        window.calls = deque(_Call(at, tokens) for at, tokens in sorted(calls))

    async def acquire(self, model: str, tokens: int, *, max_wait: float) -> _Call:
        """Reserve capacity, waiting up to `max_wait` seconds. Returns a reservation to settle."""
        window = self._window(model)
        deadline = self._clock() + max_wait
        async with window.lock:
            while True:
                wait = self._wait_time(window, tokens)
                if wait <= 0:
                    call = _Call(self._clock(), tokens)
                    window.calls.append(call)
                    return call
                if self._clock() + wait > deadline:
                    raise QuotaExceededError(
                        f"No capacity left on {model}", retry_after=wait, daily=wait > MINUTE
                    )
                await asyncio.sleep(min(wait, 1.0))

    def settle(self, call: _Call, actual_tokens: int) -> None:
        """Replace the estimate with what the call really used."""
        call.tokens = actual_tokens

    def release(self, model: str, call: _Call) -> None:
        """Forget a call that never reached the provider."""
        window = self._window(model)
        if call in window.calls:
            window.calls.remove(call)

    def block(self, model: str, seconds: float) -> None:
        """Honour a retry-after sent by the provider, which knows its limits better than we do."""
        window = self._window(model)
        window.blocked_until = max(window.blocked_until, self._clock() + seconds)

    def status(self, model: str) -> QuotaStatus:
        window = self._window(model)
        self._prune(window)
        requests, tokens = len(window.calls), sum(call.tokens for call in window.calls)
        limits = self._limits
        blocked = window.blocked_until - self._clock() > MINUTE
        return QuotaStatus(
            model=model,
            requests_left_today=0
            if blocked
            else (max(0, limits.requests_per_day - requests) if limits.requests_per_day else None),
            tokens_left_today=0
            if blocked
            else (max(0, limits.tokens_per_day - tokens) if limits.tokens_per_day else None),
        )

    def _window(self, model: str) -> _ModelWindow:
        return self._models.setdefault(model, _ModelWindow())

    def _prune(self, window: _ModelWindow) -> None:
        cutoff = self._clock() - DAY
        while window.calls and window.calls[0].at < cutoff:
            window.calls.popleft()

    def _wait_time(self, window: _ModelWindow, tokens: int) -> float:
        """Seconds until a call of this size fits every limit. 0 means now."""
        self._prune(window)
        now = self._clock()
        waits = [window.blocked_until - now]
        for span, max_requests, max_tokens in (
            (MINUTE, self._limits.requests_per_minute, self._limits.tokens_per_minute),
            (DAY, self._limits.requests_per_day, self._limits.tokens_per_day),
        ):
            recent = [call for call in window.calls if call.at > now - span]
            if max_requests and len(recent) >= max_requests:
                waits.append(recent[len(recent) - max_requests].at + span - now)
            if max_tokens and recent:
                # Drop the oldest calls until this one fits. A call larger than the whole
                # limit waits for an empty window, then lets the provider decide.
                used = sum(call.tokens for call in recent)
                for call in recent:
                    if used + tokens <= max_tokens:
                        break
                    used -= call.tokens
                    waits.append(call.at + span - now)
        return max(0.0, *waits)
