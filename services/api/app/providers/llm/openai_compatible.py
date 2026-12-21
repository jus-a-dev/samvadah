"""Adapter for any endpoint that speaks the OpenAI chat-completions protocol (Groq by default)."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from typing import Any

import openai
from openai import AsyncOpenAI
from pydantic import BaseModel

from app.providers.errors import InvalidOutputError, ProviderError, QuotaExceededError
from app.providers.llm.base import LLMRequest, LLMResult, TextStream, Usage
from app.schemas.llm import to_strict_schema


class OpenAICompatibleLLM:
    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        timeout: float,
        temperature: float,
        reasoning_effort: str = "",
    ) -> None:
        # Retries are handled by LLMService, which can switch models instead of waiting.
        self._client = AsyncOpenAI(base_url=base_url, api_key=api_key, timeout=timeout, max_retries=0)
        self._temperature = temperature
        self._reasoning_effort = reasoning_effort

    def _arguments(self, model: str, request: LLMRequest) -> dict[str, Any]:
        temperature = self._temperature if request.temperature is None else request.temperature
        arguments: dict[str, Any] = {
            "model": model,
            "messages": [
                {"role": "system", "content": request.system},
                {"role": "user", "content": request.user},
            ],
            "max_completion_tokens": request.max_output_tokens,
            "temperature": temperature,
        }
        if self._reasoning_effort and "gpt-oss" in model:
            arguments["reasoning_effort"] = self._reasoning_effort
            arguments["extra_body"] = {"include_reasoning": False}
        return arguments

    async def complete_json(self, model: str, request: LLMRequest, schema: type[BaseModel]) -> LLMResult:
        try:
            response = await self._client.chat.completions.create(
                **self._arguments(model, request),
                response_format={
                    "type": "json_schema",
                    "json_schema": {
                        "name": schema.__name__,
                        "strict": True,
                        "schema": to_strict_schema(schema),
                    },
                },
            )
        except openai.OpenAIError as error:
            raise translate_error(error) from error
        choice = response.choices[0]
        if choice.finish_reason == "length":
            raise InvalidOutputError("The model ran out of output tokens before finishing its JSON")
        return LLMResult(text=choice.message.content or "", usage=_usage(response.usage))

    async def stream_text(self, model: str, request: LLMRequest) -> TextStream:
        try:
            response = await self._client.chat.completions.create(
                **self._arguments(model, request), stream=True, stream_options={"include_usage": True}
            )
        except openai.OpenAIError as error:
            raise translate_error(error) from error

        async def deltas() -> AsyncGenerator[str]:
            try:
                async for chunk in response:
                    if chunk.usage:
                        stream.usage = _usage(chunk.usage)
                    if chunk.choices and chunk.choices[0].delta.content:
                        yield chunk.choices[0].delta.content
            except openai.OpenAIError as error:
                raise translate_error(error) from error
            finally:
                await response.close()

        stream = TextStream(deltas=deltas())
        return stream

    async def close(self) -> None:
        await self._client.close()


def _usage(usage: Any) -> Usage:
    if usage is None:
        return Usage()
    return Usage(prompt_tokens=usage.prompt_tokens or 0, completion_tokens=usage.completion_tokens or 0)


def translate_error(error: openai.OpenAIError) -> ProviderError:
    """Map SDK exceptions to ours. Messages stay generic so response bodies never reach users."""
    if isinstance(error, openai.RateLimitError):
        body = str(error).lower()
        daily = "per day" in body or "(rpd)" in body or "(tpd)" in body
        return QuotaExceededError(
            "The language model's rate limit was reached",
            retry_after=_retry_after(error.response.headers.get("retry-after")),
            daily=daily,
        )
    if isinstance(error, openai.APITimeoutError):
        return ProviderError("The language model took too long to answer")
    if isinstance(error, openai.APIConnectionError):
        return ProviderError("Could not reach the language model service")
    if isinstance(error, openai.AuthenticationError | openai.PermissionDeniedError):
        return ProviderError("The language model service rejected the API key", retryable=False)
    if isinstance(error, openai.BadRequestError):
        if "json" in str(error).lower() or "schema" in str(error).lower():
            return InvalidOutputError("The language model could not produce valid structured output")
        return ProviderError("The language model rejected the request", retryable=False)
    if isinstance(error, openai.APIStatusError):
        return ProviderError(f"The language model service returned an error ({error.status_code})")
    return ProviderError("The language model call failed")


def _retry_after(value: str | None) -> float | None:
    try:
        return float(value) if value else None
    except ValueError:
        return None
