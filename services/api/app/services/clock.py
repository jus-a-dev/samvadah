"""Interview time. The clock runs only while a candidate is connected."""

from __future__ import annotations

from datetime import UTC, datetime

from app.db.models import InterviewSession


def now() -> datetime:
    return datetime.now(UTC)


def elapsed_seconds(session: InterviewSession, at: datetime | None = None) -> float:
    running = 0.0
    if session.clock_started_at is not None:
        running = max(0.0, ((at or now()) - session.clock_started_at).total_seconds())
    return session.active_seconds + running


def remaining_seconds(session: InterviewSession, at: datetime | None = None) -> float:
    return max(0.0, session.configuration.duration_minutes * 60 - elapsed_seconds(session, at))


def start_clock(session: InterviewSession) -> None:
    if session.clock_started_at is None:
        session.clock_started_at = now()


def save_clock(session: InterviewSession, *, keep_running: bool) -> None:
    """Bank the running time. Called regularly, so a crash loses only a few seconds."""
    if session.clock_started_at is None:
        return
    moment = now()
    session.active_seconds = elapsed_seconds(session, moment)
    session.clock_started_at = moment if keep_running else None
