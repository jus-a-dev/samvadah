"""One spoken answer: relays audio, notices silence, and produces the final transcript."""

from __future__ import annotations

import array
import asyncio
import logging
import sys
import time
from collections.abc import Callable, Sequence
from contextlib import suppress
from typing import Any

from app.config import Settings
from app.providers.errors import ProviderError
from app.providers.stt.base import BYTES_PER_SECOND, SttStream, TranscriptResult
from app.services.speech import SpeechRecognizer

logger = logging.getLogger(__name__)

TICK_SECONDS = 0.25
MIN_SPEECH_LEVEL = 350.0

Emit = Callable[..., None]


class VoiceTurn:
    """Collects one answer. The recording stays in memory so a lost connection can be recovered."""

    def __init__(
        self,
        recognizer: SpeechRecognizer,
        settings: Settings,
        keyterms: Sequence[str],
        emit: Emit,
        on_silence: Callable[[], Any],
        *,
        auto_finish: bool,
    ) -> None:
        self._recognizer = recognizer
        self._settings = settings
        self._keyterms = list(keyterms)
        self._emit = emit
        self._on_silence = on_silence
        self.auto_finish = auto_finish
        self.pcm = bytearray()
        self._stream: SttStream | None = None
        self._stream_failed = False
        self._partial = ""
        self._last_voice: float | None = None
        self._countdown: int | None = None
        self._noise_level = MIN_SPEECH_LEVEL / 2
        self._tasks: list[asyncio.Task[None]] = []

    @property
    def duration(self) -> float:
        return len(self.pcm) / BYTES_PER_SECOND

    async def open(self) -> None:
        self._stream = await self._recognizer.open_stream(self._keyterms)
        self._tasks = [asyncio.create_task(self._read_events()), asyncio.create_task(self._watch_silence())]

    async def feed(self, pcm: bytes) -> None:
        """Add audio. Chunks must hold whole 16-bit samples."""
        if len(pcm) % 2:
            pcm = pcm[:-1]
        self.pcm.extend(pcm)
        assert self._stream is not None
        # Also used once live transcription is lost, or a long pause would never end the answer.
        if (self._stream_failed or not self._stream.detects_speech) and self._is_loud(pcm):
            self._heard_voice()
        if not self._stream_failed:
            try:
                await self._stream.send(pcm)
            except ProviderError as error:
                # Keep recording; the whole answer is transcribed again at the end.
                self._stream_failed = True
                logger.warning("Live transcription stopped, recording continues: %s", error)

    async def finish(self) -> TranscriptResult:
        assert self._stream is not None
        await self._stop_tasks()
        if not self._stream_failed:
            try:
                return await self._stream.finish()
            except ProviderError as error:
                logger.warning("Live transcript lost, transcribing the recording: %s", error)
        await self._stream.abort()
        return await self._recognizer.recover(bytes(self.pcm), self._keyterms)

    async def abort(self) -> None:
        await self._stop_tasks()
        if self._stream is not None:
            await self._stream.abort()

    async def _stop_tasks(self) -> None:
        current = asyncio.current_task()
        for task in self._tasks:
            if task is not current:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task

    async def _read_events(self) -> None:
        assert self._stream is not None
        async for event in self._stream.events():
            self._heard_voice()
            if event.kind == "partial" and event.text != self._partial:
                self._partial = event.text
                self._emit("transcript_partial", text=event.text)

    def _heard_voice(self) -> None:
        self._last_voice = time.monotonic()
        if self._countdown is not None:
            self._countdown = None
            self._emit("silence_cancelled")

    async def _watch_silence(self) -> None:
        """After a long pause, count down visibly and then finish. Speaking cancels it."""
        while True:
            await asyncio.sleep(TICK_SECONDS)
            if self.duration >= self._settings.max_answer_seconds:
                self._on_silence()
                return
            if self._last_voice is None:
                continue
            if not self.auto_finish:
                if self._countdown is not None:
                    self._countdown = None
                    self._emit("silence_cancelled")
                continue
            quiet = time.monotonic() - self._last_voice - self._settings.answer_silence_seconds
            if quiet < 0:
                continue
            left = self._settings.answer_countdown_seconds - int(quiet)
            if left <= 0:
                self._on_silence()
                return
            if left != self._countdown:
                self._countdown = left
                self._emit("silence_countdown", seconds=left)

    def _is_loud(self, pcm: bytes) -> bool:
        """Volume check for providers that do not report speech, adapting to background noise."""
        samples = array.array("h", pcm)
        if sys.byteorder == "big":
            samples.byteswap()
        if not samples:
            return False
        level = (sum(s * s for s in samples) / len(samples)) ** 0.5
        loud = level > max(MIN_SPEECH_LEVEL, self._noise_level * 3)
        if not loud:
            self._noise_level += 0.05 * (level - self._noise_level)
        return loud
