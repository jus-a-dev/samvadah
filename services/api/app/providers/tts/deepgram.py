"""Deepgram Aura-2 voices."""

from __future__ import annotations

import httpx

from app.providers.errors import ProviderError, QuotaExceededError
from app.providers.tts.base import AudioClip, split_text

MAX_CHARACTERS = 2_000


class DeepgramTts:
    name = "deepgram"

    def __init__(self, *, api_key: str, url: str, model: str, opt_out: bool, timeout: float) -> None:
        self._url = url
        self._parameters = {"model": model, "encoding": "mp3"}
        if opt_out:
            self._parameters["mip_opt_out"] = "true"
        self._client = httpx.AsyncClient(headers={"Authorization": f"Token {api_key}"}, timeout=timeout)

    async def synthesize(self, text: str) -> AudioClip:
        # MP3 frames are self-contained, so chunks can simply be joined.
        parts = [await self._request(chunk) for chunk in split_text(text, MAX_CHARACTERS)]
        return AudioClip(b"".join(parts), "audio/mpeg")

    async def _request(self, text: str) -> bytes:
        try:
            response = await self._client.post(self._url, params=self._parameters, json={"text": text})
        except httpx.HTTPError as error:
            raise ProviderError("Could not reach the voice service") from error
        if response.status_code in (402, 429):
            raise QuotaExceededError("The voice service has no credit or capacity left")
        if response.is_error:
            raise ProviderError(f"The voice service returned an error ({response.status_code})")
        return response.content

    async def close(self) -> None:
        await self._client.aclose()
