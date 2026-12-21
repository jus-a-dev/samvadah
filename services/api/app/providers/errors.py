"""Errors shared by every provider, so callers never handle vendor exceptions."""

from __future__ import annotations


class ProviderError(Exception):
    """A provider call failed. `retryable` means the same call may succeed later."""

    def __init__(self, message: str, *, retryable: bool = True) -> None:
        super().__init__(message)
        self.retryable = retryable


class QuotaExceededError(ProviderError):
    """A free-plan or account limit was reached."""

    def __init__(self, message: str, *, retry_after: float | None = None, daily: bool = False) -> None:
        super().__init__(message, retryable=not daily)
        self.retry_after = retry_after
        self.daily = daily


class InvalidOutputError(ProviderError):
    """The model answered, but not in the shape that was asked for."""


class ProviderNotConfiguredError(ProviderError):
    def __init__(self, message: str) -> None:
        super().__init__(message, retryable=False)
