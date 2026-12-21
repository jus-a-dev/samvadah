"""Voice output and input with a backup provider. Losing speech never stops an interview."""

from __future__ import annotations

import asyncio
import logging
from collections import OrderedDict
from collections.abc import Sequence

from app.providers.errors import ProviderError
from app.providers.stt.base import SttProvider, SttStream, TranscriptResult
from app.providers.tts.base import AudioClip, TtsProvider

logger = logging.getLogger(__name__)


class SpeechSynthesizer:
    """Tries each voice provider in turn and keeps recent clips in memory for replay."""

    def __init__(self, providers: Sequence[TtsProvider], *, cache_size: int = 64) -> None:
        self._providers = list(providers)
        self._cache: OrderedDict[str, AudioClip] = OrderedDict()
        self._cache_size = cache_size

    def cached(self, key: str) -> AudioClip | None:
        return self._cache.get(key)

    async def synthesize(self, key: str, text: str) -> AudioClip:
        if clip := self._cache.get(key):
            self._cache.move_to_end(key)
            return clip
        last_error: ProviderError = ProviderError("No voice provider is configured", retryable=False)
        for provider in self._providers:
            try:
                clip = await provider.synthesize(text)
            except ProviderError as error:
                last_error = error
                logger.warning("Voice provider %s failed: %s", provider.name, error)
                continue
            self._cache[key] = clip
            while len(self._cache) > self._cache_size:
                self._cache.popitem(last=False)
            return clip
        raise last_error

    async def close(self) -> None:
        await asyncio.gather(*(provider.close() for provider in self._providers))


class SpeechRecognizer:
    def __init__(self, providers: Sequence[SttProvider]) -> None:
        self._providers = list(providers)

    async def open_stream(self, keyterms: Sequence[str]) -> SttStream:
        last_error: ProviderError = ProviderError("No transcription provider is configured", retryable=False)
        for provider in self._providers:
            try:
                return await provider.open_stream(keyterms)
            except ProviderError as error:
                last_error = error
                logger.warning("Transcription provider %s failed: %s", provider.name, error)
        raise last_error

    async def recover(self, pcm: bytes, keyterms: Sequence[str]) -> TranscriptResult:
        """Transcribe a whole recording after live transcription broke, last provider first."""
        last_error: ProviderError = ProviderError("No transcription provider is configured", retryable=False)
        for provider in reversed(self._providers):
            try:
                return await provider.transcribe(pcm, keyterms)
            except ProviderError as error:
                last_error = error
                logger.warning("Recovery with %s failed: %s", provider.name, error)
        raise last_error

    async def close(self) -> None:
        await asyncio.gather(*(provider.close() for provider in self._providers))
