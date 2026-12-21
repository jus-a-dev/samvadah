"""Groq-hosted Whisper, for finished recordings. Used when live transcription is unavailable."""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any

import httpx

from app.providers.errors import ProviderError, QuotaExceededError
from app.providers.stt.base import BYTES_PER_SECOND, BufferedStream, TranscriptResult, pcm_to_wav

MIN_AUDIO_SECONDS = 0.3


class GroqStt:
    name = "groq"

    def __init__(self, *, api_key: str, base_url: str, model: str, language: str) -> None:
        self._model = model
        self._language = language
        self._client = httpx.AsyncClient(
            base_url=base_url, headers={"Authorization": f"Bearer {api_key}"}, timeout=60
        )

    async def open_stream(self, keyterms: Sequence[str]) -> BufferedStream:
        return BufferedStream(self, keyterms)

    async def transcribe(self, pcm: bytes, keyterms: Sequence[str]) -> TranscriptResult:
        if len(pcm) < BYTES_PER_SECOND * MIN_AUDIO_SECONDS:
            return TranscriptResult("", None, self.name)
        data = {
            "model": self._model,
            "language": self._language,
            "response_format": "verbose_json",
            "temperature": "0",
        }
        if keyterms:
            data["prompt"] = "Technical interview. Terms: " + ", ".join(keyterms)
        try:
            response = await self._client.post(
                "/audio/transcriptions",
                data=data,
                files={"file": ("answer.wav", pcm_to_wav(pcm), "audio/wav")},
            )
        except httpx.HTTPError as error:
            raise ProviderError("Could not reach the transcription service") from error
        if response.status_code == 429:
            raise QuotaExceededError("The transcription rate limit was reached")
        if response.is_error:
            raise ProviderError(f"The transcription service returned an error ({response.status_code})")
        body = response.json()
        segments = [s for s in body.get("segments") or [] if not _is_silence(s)]
        text = " ".join(str(s.get("text", "")).strip() for s in segments).strip()
        return TranscriptResult(text, _confidence(segments), self.name)

    async def close(self) -> None:
        await self._client.aclose()


def _is_silence(segment: dict[str, Any]) -> bool:
    """Whisper invents text for silence; its own scores give those segments away."""
    return float(segment.get("no_speech_prob", 0)) > 0.6 and float(segment.get("avg_logprob", 0)) < -0.7


def _confidence(segments: list[dict[str, Any]]) -> float | None:
    """Average token probability, weighted by segment length."""
    weights = [max(0.1, float(s.get("end", 0)) - float(s.get("start", 0))) for s in segments]
    if not weights:
        return None
    scores = [math.exp(float(s.get("avg_logprob", 0))) for s in segments]
    return sum(w * s for w, s in zip(weights, scores, strict=True)) / sum(weights)
