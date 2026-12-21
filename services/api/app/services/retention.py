"""Optional audio storage and automatic deletion of old data."""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import timedelta
from pathlib import Path

from sqlalchemy import select, update

from app.config import Settings
from app.db import repository as repo
from app.db.models import InterviewSession, Transcript
from app.db.session import SessionFactory
from app.graph.runner import InterviewRunner
from app.providers.stt.base import pcm_to_wav
from app.services import clock

logger = logging.getLogger(__name__)

SWEEP_SECONDS = 900


class RetentionService:
    def __init__(self, sessions: SessionFactory, runner: InterviewRunner, settings: Settings) -> None:
        self._sessions = sessions
        self._runner = runner
        self._settings = settings

    async def store_audio(self, session_id: uuid.UUID, turn_index: int, pcm: bytes) -> str | None:
        """Save a recording if retention is enabled. Returns the path relative to the audio folder."""
        if not self._settings.audio_retention_hours or not pcm:
            return None
        relative = Path(str(session_id)) / f"{turn_index}.wav"
        await asyncio.to_thread(self._write, relative, pcm_to_wav(pcm))
        return str(relative)

    def _write(self, relative: Path, data: bytes) -> None:
        path = self._settings.audio_dir / relative
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        path.write_bytes(data)
        path.chmod(0o600)

    async def delete_audio(self, session_id: uuid.UUID) -> None:
        async with self._sessions() as db:
            paths = await repo.audio_paths(db, session_id)
            await db.execute(
                update(Transcript).where(Transcript.session_id == session_id).values(audio_path=None)
            )
            await db.commit()
        await asyncio.to_thread(self._unlink, paths)

    def _unlink(self, paths: list[str]) -> None:
        for relative in paths:
            path = self._settings.audio_dir / relative
            path.unlink(missing_ok=True)
            if path.parent.is_dir() and not any(path.parent.iterdir()):
                path.parent.rmdir()

    async def delete_interview(self, session: InterviewSession) -> None:
        """Delete an interview with its answers, report, saved graph state and any audio."""
        await self.delete_audio(session.id)
        async with self._sessions() as db:
            await repo.delete_session(db, session)
            await db.commit()
        await self._runner.forget(session.id)

    async def sweep(self) -> None:
        """Delete whatever has outlived its configured retention period."""
        now = clock.now()
        if hours := self._settings.audio_retention_hours:
            async with self._sessions() as db:
                stale = await db.scalars(
                    select(Transcript.session_id)
                    .where(
                        Transcript.audio_path.is_not(None),
                        Transcript.created_at < now - timedelta(hours=hours),
                    )
                    .distinct()
                )
                sessions = list(stale)
            for session_id in sessions:
                await self.delete_audio(session_id)
        if days := self._settings.interview_retention_days:
            async with self._sessions() as db:
                expired = await db.scalars(
                    select(InterviewSession).where(InterviewSession.created_at < now - timedelta(days=days))
                )
                interviews = list(expired.unique())
            for interview in interviews:
                if not self._runner.is_busy(interview.id):
                    await self.delete_interview(interview)

    async def run_forever(self) -> None:
        while True:
            try:
                await self.sweep()
            except Exception:
                logger.exception("Retention sweep failed")
            await asyncio.sleep(SWEEP_SECONDS)
