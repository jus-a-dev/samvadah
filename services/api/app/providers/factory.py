"""Builds providers from settings. The only place that knows which vendors exist."""

from __future__ import annotations

from pydantic import BaseModel

from app.config import Settings
from app.providers.errors import ProviderNotConfiguredError
from app.providers.llm.base import LLMProvider, LLMRequest, LLMResult, TextStream
from app.providers.llm.limiter import Limits, RateLimiter
from app.providers.llm.mock import MockLLM
from app.providers.llm.openai_compatible import OpenAICompatibleLLM
from app.providers.stt.base import SttProvider
from app.providers.stt.deepgram import DeepgramStt
from app.providers.stt.groq import GroqStt
from app.providers.stt.mock import MockStt
from app.providers.tts.base import TtsProvider
from app.providers.tts.deepgram import DeepgramTts
from app.providers.tts.groq import GroqTts
from app.providers.tts.mock import MockTts

GROQ_AUDIO_URL = "https://api.groq.com/openai/v1"


class UnconfiguredLLM:
    """Lets the server start without a key and explain what is missing when it is used."""

    async def complete_json(self, model: str, request: LLMRequest, schema: type[BaseModel]) -> LLMResult:
        raise ProviderNotConfiguredError("GROQ_API_KEY is not set")

    async def stream_text(self, model: str, request: LLMRequest) -> TextStream:
        raise ProviderNotConfiguredError("GROQ_API_KEY is not set")

    async def close(self) -> None:
        return None


def build_llm(settings: Settings) -> LLMProvider:
    if settings.is_mock:
        return MockLLM()
    if not settings.language_model_key:
        return UnconfiguredLLM()
    return OpenAICompatibleLLM(
        base_url=settings.llm_base_url,
        api_key=settings.language_model_key,
        timeout=settings.llm_timeout_seconds,
        temperature=settings.llm_temperature,
        reasoning_effort=settings.llm_reasoning_effort,
    )


def build_limiter(settings: Settings) -> RateLimiter:
    if settings.is_mock:
        return RateLimiter(Limits())
    return RateLimiter(
        Limits(
            requests_per_minute=settings.llm_requests_per_minute,
            requests_per_day=settings.llm_requests_per_day,
            tokens_per_minute=settings.llm_tokens_per_minute,
            tokens_per_day=settings.llm_tokens_per_day,
        )
    )


def build_stt(settings: Settings) -> list[SttProvider]:
    """Primary first. Providers without a key are left out."""
    if settings.is_mock:
        return [MockStt()]
    providers: list[SttProvider] = []
    for name in dict.fromkeys((settings.stt_provider, settings.stt_fallback_provider)):
        if name == "mock":
            providers.append(MockStt())
        elif name == "deepgram" and settings.deepgram_api_key:
            providers.append(
                DeepgramStt(
                    api_key=settings.deepgram_api_key.get_secret_value(),
                    url=settings.deepgram_stt_url,
                    model=settings.deepgram_stt_model,
                    eot_threshold=settings.deepgram_eot_threshold,
                    eot_timeout_ms=settings.deepgram_eot_timeout_ms,
                    opt_out=settings.deepgram_opt_out,
                )
            )
        elif name == "groq" and settings.groq_api_key:
            providers.append(
                GroqStt(
                    api_key=settings.groq_api_key.get_secret_value(),
                    base_url=GROQ_AUDIO_URL,
                    model=settings.groq_stt_model,
                    language=settings.stt_language,
                )
            )
    return providers


def build_tts(settings: Settings) -> list[TtsProvider]:
    if settings.is_mock:
        return [MockTts()]
    providers: list[TtsProvider] = []
    for name in dict.fromkeys((settings.tts_provider, settings.tts_fallback_provider)):
        if name == "mock":
            providers.append(MockTts())
        elif name == "deepgram" and settings.deepgram_api_key:
            providers.append(
                DeepgramTts(
                    api_key=settings.deepgram_api_key.get_secret_value(),
                    url=settings.deepgram_tts_url,
                    model=settings.deepgram_tts_model,
                    opt_out=settings.deepgram_opt_out,
                    timeout=settings.tts_timeout_seconds,
                )
            )
        elif name == "groq" and settings.groq_api_key:
            providers.append(
                GroqTts(
                    api_key=settings.groq_api_key.get_secret_value(),
                    base_url=GROQ_AUDIO_URL,
                    model=settings.groq_tts_model,
                    voice=settings.groq_tts_voice,
                    timeout=settings.tts_timeout_seconds,
                )
            )
    return providers
