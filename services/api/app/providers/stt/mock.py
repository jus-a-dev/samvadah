"""Stand-in for tests and demo mode. Never used when INFERENCE_MODE=live."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Sequence

from app.providers.stt.base import BYTES_PER_SECOND, SttEvent, TranscriptResult

SCRIPT = (
    "This is a demo transcript. I would start by explaining the idea, then give an example "
    "from a project, and compare the trade-offs because each choice affects the result."
).split()
WORDS_PER_SECOND = 3


class MockSttStream:
    detects_speech = True

    def __init__(self) -> None:
        self._bytes = 0
        self._shown = 0
        self._events: asyncio.Queue[SttEvent | None] = asyncio.Queue()

    def _text(self) -> str:
        count = int(self._bytes / BYTES_PER_SECOND * WORDS_PER_SECOND)
        return " ".join(SCRIPT[: max(count, 0)])

    async def send(self, pcm: bytes) -> None:
        if not self._bytes:
            self._events.put_nowait(SttEvent("speech"))
        self._bytes += len(pcm)
        text = self._text()
        if len(text) > self._shown:
            self._shown = len(text)
            self._events.put_nowait(SttEvent("partial", text))

    async def events(self) -> AsyncIterator[SttEvent]:
        while (event := await self._events.get()) is not None:
            yield event

    async def finish(self) -> TranscriptResult:
        self._events.put_nowait(None)
        return TranscriptResult(self._text(), 0.95, "mock")

    async def abort(self) -> None:
        self._events.put_nowait(None)


class MockStt:
    name = "mock"

    async def open_stream(self, keyterms: Sequence[str]) -> MockSttStream:
        return MockSttStream()

    async def transcribe(self, pcm: bytes, keyterms: Sequence[str]) -> TranscriptResult:
        stream = MockSttStream()
        await stream.send(pcm)
        return await stream.finish()

    async def close(self) -> None:
        return None
