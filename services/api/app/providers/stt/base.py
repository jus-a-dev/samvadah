"""Speech-to-text interface.

A provider either streams (partial results while the candidate talks) or only transcribes
finished recordings. `BufferedStream` lets the second kind be used through the first interface.
Audio is always 16 kHz, mono, signed 16-bit little-endian PCM.
"""

from __future__ import annotations

import asyncio
import io
import wave
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from typing import Literal, Protocol

SAMPLE_RATE = 16_000
BYTES_PER_SECOND = SAMPLE_RATE * 2


@dataclass(frozen=True)
class TranscriptResult:
    text: str
    confidence: float | None
    provider: str


@dataclass(frozen=True)
class SttEvent:
    """`speech` means a voice was heard; `partial` carries the full transcript so far."""

    kind: Literal["speech", "partial"]
    text: str = ""


class SttStream(Protocol):
    # True when the stream itself reports speech, so callers need no volume-based detection.
    detects_speech: bool

    async def send(self, pcm: bytes) -> None: ...

    def events(self) -> AsyncIterator[SttEvent]: ...

    async def finish(self) -> TranscriptResult:
        """Stop listening and return the final transcript. Raises ProviderError on failure."""
        ...

    async def abort(self) -> None: ...


class SttProvider(Protocol):
    name: str

    async def open_stream(self, keyterms: Sequence[str]) -> SttStream: ...

    async def transcribe(self, pcm: bytes, keyterms: Sequence[str]) -> TranscriptResult: ...

    async def close(self) -> None: ...


class BufferedStream:
    """Collects audio and transcribes it once, for providers without live streaming."""

    detects_speech = False

    def __init__(self, provider: SttProvider, keyterms: Sequence[str]) -> None:
        self._provider = provider
        self._keyterms = keyterms
        self._pcm = bytearray()
        self._closed = asyncio.Event()

    async def send(self, pcm: bytes) -> None:
        self._pcm.extend(pcm)

    async def events(self) -> AsyncIterator[SttEvent]:
        await self._closed.wait()
        return
        yield  # pragma: no cover - makes this an async generator

    async def finish(self) -> TranscriptResult:
        self._closed.set()
        return await self._provider.transcribe(bytes(self._pcm), self._keyterms)

    async def abort(self) -> None:
        self._closed.set()
        self._pcm.clear()


def pcm_to_wav(pcm: bytes) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(SAMPLE_RATE)
        wav.writeframes(pcm)
    return buffer.getvalue()
