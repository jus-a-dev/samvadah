"""Groq-hosted Orpheus voices. Limited to 200 characters a request, so text is sent in pieces."""

from __future__ import annotations

import io
import wave

import httpx

from app.providers.errors import ProviderError, QuotaExceededError
from app.providers.tts.base import AudioClip, split_text

MAX_CHARACTERS = 200


class GroqTts:
    name = "groq"

    def __init__(self, *, api_key: str, base_url: str, model: str, voice: str, timeout: float) -> None:
        self._body = {"model": model, "voice": voice, "response_format": "wav"}
        self._client = httpx.AsyncClient(
            base_url=base_url, headers={"Authorization": f"Bearer {api_key}"}, timeout=timeout
        )

    async def synthesize(self, text: str) -> AudioClip:
        parts = [await self._request(chunk) for chunk in split_text(text, MAX_CHARACTERS)]
        return AudioClip(join_wavs(parts), "audio/wav")

    async def _request(self, text: str) -> bytes:
        try:
            response = await self._client.post("/audio/speech", json={**self._body, "input": text})
        except httpx.HTTPError as error:
            raise ProviderError("Could not reach the backup voice service") from error
        if response.status_code == 429:
            raise QuotaExceededError("The backup voice service's rate limit was reached")
        if response.is_error:
            raise ProviderError(f"The backup voice service returned an error ({response.status_code})")
        return response.content

    async def close(self) -> None:
        await self._client.aclose()


def join_wavs(parts: list[bytes]) -> bytes:
    if len(parts) == 1:
        return parts[0]
    output = io.BytesIO()
    with wave.open(output, "wb") as target:
        for index, part in enumerate(parts):
            with wave.open(io.BytesIO(part)) as source:
                if index == 0:
                    target.setnchannels(source.getnchannels())
                    target.setsampwidth(source.getsampwidth())
                    target.setframerate(source.getframerate())
                target.writeframes(source.readframes(source.getnframes()))
    return output.getvalue()
