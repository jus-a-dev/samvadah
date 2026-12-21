"""Deepgram Flux: live transcription over a WebSocket.

Flux splits speech into turns. An interview answer often contains thinking pauses, so one
answer can span several turns; the stream keeps the latest text of each and joins them.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlencode

from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed, InvalidStatus, WebSocketException

from app.providers.errors import ProviderError, QuotaExceededError
from app.providers.stt.base import (
    BYTES_PER_SECOND,
    SAMPLE_RATE,
    SttEvent,
    TranscriptResult,
)

logger = logging.getLogger(__name__)

FINISH_TIMEOUT = 5.0
CHUNK_BYTES = BYTES_PER_SECOND * 80 // 1000


@dataclass
class _Turn:
    text: str = ""
    confidences: list[float] = field(default_factory=list)


class DeepgramStream:
    detects_speech = True

    def __init__(self, connection: ClientConnection, provider: str) -> None:
        self._connection = connection
        self._provider = provider
        self._turns: dict[int, _Turn] = {}
        self._events: asyncio.Queue[SttEvent | None] = asyncio.Queue()
        self._error: ProviderError | None = None
        self._finishing = False
        self._reader = asyncio.create_task(self._read())

    async def send(self, pcm: bytes) -> None:
        if self._error:
            raise self._error
        try:
            await self._connection.send(pcm)
        except ConnectionClosed as error:
            raise ProviderError("The live transcription connection was lost") from error

    async def events(self) -> AsyncIterator[SttEvent]:
        while (event := await self._events.get()) is not None:
            yield event

    async def finish(self) -> TranscriptResult:
        self._finishing = True
        try:
            await self._connection.send(json.dumps({"type": "ForceEndTurn"}))
            await self._connection.send(json.dumps({"type": "CloseStream"}))
            await asyncio.wait_for(asyncio.shield(self._reader), FINISH_TIMEOUT)
        except (ConnectionClosed, TimeoutError):
            logger.warning("Deepgram did not close the stream cleanly; using the text received so far")
        finally:
            await self.abort()
        if self._error:
            raise self._error
        confidences = [value for turn in self._turns.values() for value in turn.confidences]
        return TranscriptResult(
            text=self._text(),
            confidence=sum(confidences) / len(confidences) if confidences else None,
            provider=self._provider,
        )

    async def abort(self) -> None:
        self._reader.cancel()
        await self._connection.close()
        self._events.put_nowait(None)

    def _text(self) -> str:
        return " ".join(turn.text for _, turn in sorted(self._turns.items()) if turn.text).strip()

    async def _read(self) -> None:
        try:
            async for raw in self._connection:
                self._handle(json.loads(raw))
        except ConnectionClosed as error:
            if not self._finishing:
                self._error = ProviderError("The live transcription connection was lost")
                logger.warning("Deepgram connection closed early: %s", error)
        finally:
            self._events.put_nowait(None)

    def _handle(self, message: dict[str, Any]) -> None:
        kind = message.get("type")
        if kind == "Error":
            logger.error("Deepgram error %s", message.get("code"))
            self._error = ProviderError("The live transcription service reported an error")
            return
        if kind == "Warning":
            logger.warning("Deepgram warning %s", message.get("code"))
            return
        if kind != "TurnInfo":
            return
        text = str(message.get("transcript") or "").strip()
        event = message.get("event")
        if event == "StartOfTurn":
            self._events.put_nowait(SttEvent("speech"))
        if not text:
            return
        turn = self._turns.setdefault(int(message.get("turn_index", 0)), _Turn())
        changed = text != turn.text
        turn.text = text
        turn.confidences = [
            float(word["confidence"])
            for word in message.get("words", [])
            if word.get("confidence") is not None
        ]
        if changed:
            self._events.put_nowait(SttEvent("partial", self._text()))


class DeepgramStt:
    name = "deepgram"

    def __init__(
        self,
        *,
        api_key: str,
        url: str,
        model: str,
        eot_threshold: float,
        eot_timeout_ms: int,
        opt_out: bool,
    ) -> None:
        self._headers = {"Authorization": f"Token {api_key}"}
        self._url = url
        self._parameters: list[tuple[str, str]] = [
            ("model", model),
            ("encoding", "linear16"),
            ("sample_rate", str(SAMPLE_RATE)),
            ("eot_threshold", str(eot_threshold)),
            ("eot_timeout_ms", str(eot_timeout_ms)),
        ]
        if opt_out:
            self._parameters.append(("mip_opt_out", "true"))

    async def open_stream(self, keyterms: Sequence[str]) -> DeepgramStream:
        query = urlencode(self._parameters + [("keyterm", term) for term in keyterms])
        try:
            connection = await connect(
                f"{self._url}?{query}", additional_headers=self._headers, open_timeout=8, max_size=2**20
            )
        except InvalidStatus as error:
            status = error.response.status_code
            if status in (402, 429):
                raise QuotaExceededError("Deepgram has no credit or capacity left") from error
            raise ProviderError(
                f"Deepgram refused the connection ({status})", retryable=status >= 500
            ) from error
        except (OSError, TimeoutError, WebSocketException) as error:
            raise ProviderError("Could not reach Deepgram") from error
        return DeepgramStream(connection, self.name)

    async def transcribe(self, pcm: bytes, keyterms: Sequence[str]) -> TranscriptResult:
        stream = await self.open_stream(keyterms)
        try:
            for start in range(0, len(pcm), CHUNK_BYTES):
                await stream.send(pcm[start : start + CHUNK_BYTES])
        except ProviderError:
            await stream.abort()
            raise
        return await stream.finish()

    async def close(self) -> None:
        return None
