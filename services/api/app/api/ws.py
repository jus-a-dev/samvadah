"""Live interview connection.

The browser sends JSON messages and, while listening, binary audio (16 kHz mono PCM).
The server sends JSON events. Everything important is also in the database, so a browser that
reconnects receives a full `state` event and carries on.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from contextlib import suppress
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from pydantic import TypeAdapter, ValidationError

from app.api.deps import get_container, read_user_id
from app.container import Container
from app.db import repository as repo
from app.graph.runner import SETTLED, InterviewStateError
from app.providers.errors import ProviderError
from app.schemas.api import (
    AutoFinish,
    ClientMessage,
    EndInterview,
    ListenCancel,
    ListenStart,
    ListenStop,
    Retry,
    SkipQuestion,
    SubmitAnswer,
)
from app.schemas.enums import SessionStatus
from app.services import clock
from app.services.events import Event
from app.services.interview_service import describe_interview, transcription_keyterms
from app.services.voice import VoiceTurn

logger = logging.getLogger(__name__)
router = APIRouter()

CLOCK_SAVE_SECONDS = 10
MAX_AUDIO_MESSAGE = 64 * 1024
CLOSE_NOT_ALLOWED = 4403
CLOSE_NOT_FOUND = 4404

_messages: TypeAdapter[Any] = TypeAdapter(ClientMessage)


@router.websocket("/ws/interviews/{interview_id}")
async def interview_socket(websocket: WebSocket, interview_id: uuid.UUID) -> None:
    container = get_container(websocket)
    await websocket.accept()
    # Browsers do not apply CORS to WebSockets, so the origin is checked here.
    origin = (websocket.headers.get("origin") or "").rstrip("/")
    if origin not in container.settings.allowed_origins:
        await websocket.close(CLOSE_NOT_ALLOWED, "Origin not allowed")
        return
    user_id = read_user_id(websocket, container.settings)
    async with container.sessions() as db:
        session = await repo.get_session(db, interview_id, user_id=user_id) if user_id else None
    if session is None:
        await websocket.close(CLOSE_NOT_FOUND, "Interview not found")
        return
    await LiveConnection(websocket, container, interview_id).run()


class LiveConnection:
    def __init__(self, websocket: WebSocket, container: Container, session_id: uuid.UUID) -> None:
        self._ws = websocket
        self._c = container
        self._session_id = session_id
        self._voice: VoiceTurn | None = None
        self._voice_turn_index = -1
        self._auto_finish = True
        self._finishing: asyncio.Task[None] | None = None
        self._queue: asyncio.Queue[Event] = asyncio.Queue()

    async def run(self) -> None:
        with self._c.events.subscribe(self._session_id) as self._queue:
            await self._set_clock(running=True)
            self._c.runner.spawn(self._session_id, self._c.runner.recover(self._session_id))
            # Let recovery take its lock first, so the state sent below is up to date.
            await asyncio.sleep(0)
            await self._send_state()
            background = [asyncio.create_task(self._send_events()), asyncio.create_task(self._keep_clock())]
            try:
                await self._receive()
            except WebSocketDisconnect:
                pass
            finally:
                for task in [*background, *([self._finishing] if self._finishing else [])]:
                    task.cancel()
                    with suppress(asyncio.CancelledError, Exception):
                        await task
                if self._voice:
                    await self._voice.abort()
        if not self._c.events.listeners(self._session_id):
            await self._set_clock(running=False)

    # --- Outgoing -------------------------------------------------------------------------

    def _emit(self, kind: str, **data: Any) -> None:
        """Send to this browser only. Shared events go through the event bus."""
        self._queue.put_nowait({"type": kind, **data})

    async def _send_events(self) -> None:
        while True:
            event = await self._queue.get()
            if event["type"] == SETTLED:
                await self._send_state()
            else:
                await self._ws.send_json(event)

    async def _send_state(self) -> None:
        async with self._c.sessions() as db:
            session = await repo.get_session(db, self._session_id)
            if session is None:
                return
            state = await describe_interview(db, session, self._c.runner)
        self._emit("state", interview=state.model_dump(mode="json"))

    # --- Incoming -------------------------------------------------------------------------

    async def _receive(self) -> None:
        while True:
            message = await self._ws.receive()
            if message["type"] == "websocket.disconnect":
                return
            if (audio := message.get("bytes")) is not None:
                await self._on_audio(audio)
                continue
            try:
                parsed = _messages.validate_json(message.get("text") or "")
            except ValidationError:
                self._emit(
                    "error", code="invalid_message", message="The server did not understand that request"
                )
                continue
            try:
                await self._on_message(parsed)
            except InterviewStateError as error:
                self._emit("error", code="invalid_state", message=str(error))

    async def _on_message(self, message: Any) -> None:
        runner, session_id = self._c.runner, self._session_id
        match message:
            case ListenStart():
                await self._start_listening(message.turn_index)
            case ListenStop():
                self._finish_listening()
            case ListenCancel():
                await self._cancel_listening()
            case AutoFinish():
                self._auto_finish = message.enabled
                if self._voice:
                    self._voice.auto_finish = message.enabled
            case SubmitAnswer():
                await self._cancel_listening()
                runner.spawn(
                    session_id,
                    runner.answer(session_id, message.turn_index, text=message.text, source=message.source),
                )
            case SkipQuestion():
                await self._cancel_listening()
                runner.spawn(
                    session_id,
                    runner.answer(session_id, message.turn_index, text="", source="text", skipped=True),
                )
            case EndInterview():
                await self._cancel_listening()
                runner.spawn(session_id, runner.finish(session_id))
            case Retry():
                runner.spawn(session_id, runner.recover(session_id))

    # --- Voice ----------------------------------------------------------------------------

    async def _start_listening(self, turn_index: int) -> None:
        if self._voice or self._finishing:
            return
        if self._c.runner.is_busy(self._session_id):
            raise InterviewStateError("The interviewer is still working on the previous answer")
        if await self._c.runner.waiting_turn(self._session_id) != turn_index:
            raise InterviewStateError("This question is no longer open")
        async with self._c.sessions() as db:
            session = await repo.get_session(db, self._session_id)
            assert session is not None
            keyterms = await transcription_keyterms(db, session)
        voice = VoiceTurn(
            self._c.recognizer,
            self._c.settings,
            keyterms,
            self._emit,
            self._finish_listening,
            auto_finish=self._auto_finish,
        )
        try:
            await voice.open()
        except ProviderError as error:
            logger.warning("Could not start listening: %s", error)
            self._emit(
                "error",
                code="voice_unavailable",
                message="Voice input is unavailable. Please type your answer.",
            )
            return
        self._voice, self._voice_turn_index = voice, turn_index
        self._emit("listening_started", turn_index=turn_index)

    async def _on_audio(self, audio: bytes) -> None:
        # Audio still in flight after listening stopped is expected and ignored.
        if self._voice and not self._finishing and len(audio) <= MAX_AUDIO_MESSAGE:
            await self._voice.feed(audio)

    def _finish_listening(self) -> None:
        if self._voice and not self._finishing:
            self._finishing = asyncio.create_task(self._transcribe(self._voice, self._voice_turn_index))

    async def _transcribe(self, voice: VoiceTurn, turn_index: int) -> None:
        self._emit("audio_received", seconds=round(voice.duration, 1))
        try:
            result = await voice.finish()
            await self._save_transcript(voice, turn_index, result.text, result.confidence, result.provider)
        except ProviderError as error:
            logger.warning("Transcription failed: %s", error)
            self._emit(
                "error",
                code="transcription_failed",
                message="Your answer could not be transcribed. Record it again or type it.",
            )
        finally:
            self._voice = None
            self._finishing = None

    async def _save_transcript(
        self, voice: VoiceTurn, turn_index: int, text: str, confidence: float | None, provider: str
    ) -> None:
        settings = self._c.settings
        low = confidence is not None and confidence < settings.stt_low_confidence_threshold
        if text:
            audio_path = await self._c.retention.store_audio(self._session_id, turn_index, bytes(voice.pcm))
            async with self._c.sessions() as db:
                question = await repo.get_question(db, self._session_id, turn_index)
                assert question is not None
                await repo.save_transcript(
                    db,
                    question.id,
                    session_id=self._session_id,
                    raw_text=text,
                    corrected=False,
                    confidence=confidence,
                    low_confidence=low,
                    provider=provider,
                    duration_seconds=voice.duration,
                    audio_path=audio_path,
                )
                await db.commit()
        # Silence and doubtful transcripts always wait for the candidate.
        automatic = bool(text) and not low
        self._emit(
            "transcription_completed",
            turn_index=turn_index,
            text=text,
            confidence=confidence,
            low_confidence=low,
            auto_submit_seconds=settings.transcript_auto_submit_seconds if automatic else 0,
        )

    async def _cancel_listening(self) -> None:
        if self._finishing:
            return
        if self._voice:
            voice, self._voice = self._voice, None
            await voice.abort()

    # --- Clock ----------------------------------------------------------------------------

    async def _keep_clock(self) -> None:
        while True:
            await asyncio.sleep(CLOCK_SAVE_SECONDS)
            async with self._c.sessions() as db:
                session = await repo.get_session(db, self._session_id, lock=True)
                if session is None:
                    return
                clock.save_clock(session, keep_running=True)
                await db.commit()

    async def _set_clock(self, *, running: bool) -> None:
        async with self._c.sessions() as db:
            session = await repo.get_session(db, self._session_id, lock=True)
            if session is None:
                return
            if running and session.status == SessionStatus.IN_PROGRESS:
                clock.start_clock(session)
            elif not running:
                clock.save_clock(session, keep_running=False)
            await db.commit()
