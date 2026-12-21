"""Real adapters against local servers that imitate each vendor's documented protocol."""

from __future__ import annotations

import asyncio
import io
import json
import wave
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from websockets.asyncio.server import ServerConnection
from websockets.asyncio.server import serve as serve_websocket

from app.config import Settings
from app.providers.errors import InvalidOutputError, ProviderError, QuotaExceededError
from app.providers.factory import build_stt, build_tts
from app.providers.llm.base import LLMRequest
from app.providers.llm.openai_compatible import OpenAICompatibleLLM
from app.providers.stt.base import pcm_to_wav
from app.providers.stt.deepgram import DeepgramStt
from app.providers.stt.groq import GroqStt
from app.providers.tts.base import AudioClip
from app.providers.tts.deepgram import DeepgramTts
from app.providers.tts.groq import GroqTts
from app.schemas.llm import PlannerDecision
from app.services.speech import SpeechSynthesizer

from .conftest import make_settings, serve

DECISION = {
    "action": "FOLLOW_UP",
    "topic": "Trees",
    "difficulty": 3,
    "next_question": "Why balance a tree?",
    "objective": "Depth",
    "decision_summary": "Shallow answer.",
    "estimated_time_seconds": 60,
}
REQUEST = LLMRequest(role="planner", system="s", user="u", max_output_tokens=100)


class Vendor:
    """Records requests and answers with whatever the test sets."""

    def __init__(self) -> None:
        self.app = FastAPI()
        self.requests: list[tuple[str, Any]] = []
        self.reply: Callable[[Request], Response] = lambda _: Response(status_code=500)
        self.app.add_api_route("/{path:path}", self._handle, methods=["POST"])

    async def _handle(self, request: Request) -> Response:
        kind = request.headers.get("content-type", "")
        body = await request.json() if "json" in kind else dict(await request.form())
        self.requests.append((request.url.path, body))
        self.authorization = request.headers.get("authorization")
        self.query = dict(request.query_params)
        return self.reply(request)


@pytest.fixture
async def vendor() -> AsyncIterator[tuple[Vendor, str]]:
    fake = Vendor()
    async with serve(fake.app) as host:
        yield fake, f"http://{host}"


# --- Language model ----------------------------------------------------------------------


def completion(content: str, finish: str = "stop") -> Response:
    return JSONResponse(
        {
            "id": "1",
            "object": "chat.completion",
            "created": 0,
            "model": "m",
            "choices": [
                {"index": 0, "finish_reason": finish, "message": {"role": "assistant", "content": content}}
            ],
            "usage": {"prompt_tokens": 40, "completion_tokens": 10, "total_tokens": 50},
        }
    )


def make_llm(url: str) -> OpenAICompatibleLLM:
    return OpenAICompatibleLLM(base_url=url, api_key="k", timeout=5, temperature=0.4, reasoning_effort="low")


async def test_structured_request_and_response(vendor: tuple[Vendor, str]) -> None:
    fake, url = vendor
    fake.reply = lambda _: completion(json.dumps(DECISION))
    llm = make_llm(url)
    result = await llm.complete_json("openai/gpt-oss-120b", REQUEST, PlannerDecision)
    assert PlannerDecision.model_validate_json(result.text).topic == "Trees"
    assert result.usage.total == 50
    path, body = fake.requests[0]
    assert path == "/chat/completions" and fake.authorization == "Bearer k"
    assert body["response_format"]["json_schema"]["strict"] is True
    assert body["reasoning_effort"] == "low" and body["include_reasoning"] is False
    await llm.complete_json("some/other-model", REQUEST, PlannerDecision)
    assert "reasoning_effort" not in fake.requests[1][1]


async def test_streamed_text(vendor: tuple[Vendor, str]) -> None:
    fake, url = vendor

    async def chunks() -> AsyncIterator[str]:
        base = {"id": "1", "object": "chat.completion.chunk", "created": 0, "model": "m"}
        for word in ("Why ", "balance ", "it?"):
            choice = {"index": 0, "delta": {"content": word}, "finish_reason": None}
            yield f"data: {json.dumps({**base, 'choices': [choice]})}\n\n"
        usage = {"prompt_tokens": 7, "completion_tokens": 3, "total_tokens": 10}
        yield f"data: {json.dumps({**base, 'choices': [], 'usage': usage})}\n\ndata: [DONE]\n\n"

    fake.reply = lambda _: StreamingResponse(chunks(), media_type="text/event-stream")
    stream = await make_llm(url).stream_text("m", REQUEST)
    assert [delta async for delta in stream.deltas] == ["Why ", "balance ", "it?"]
    assert stream.usage.total == 10


@pytest.mark.parametrize(
    ("status", "message", "headers", "expected", "daily"),
    [
        (429, "Limit reached on tokens per minute (TPM)", {"retry-after": "7"}, QuotaExceededError, False),
        (429, "Limit reached on requests per day (RPD)", {}, QuotaExceededError, True),
        (400, "Failed to generate JSON", {}, InvalidOutputError, None),
        (401, "Invalid API key gsk_abc", {}, ProviderError, None),
        (503, "Over capacity", {}, ProviderError, None),
    ],
)
async def test_errors_are_translated(
    vendor: tuple[Vendor, str], status: int, message: str, headers: dict[str, str], expected: type, daily: Any
) -> None:
    fake, url = vendor
    fake.reply = lambda _: JSONResponse({"error": {"message": message}}, status_code=status, headers=headers)
    with pytest.raises(expected) as caught:
        await make_llm(url).complete_json("m", REQUEST, PlannerDecision)
    assert "gsk_abc" not in str(caught.value)
    if isinstance(caught.value, QuotaExceededError):
        assert caught.value.daily is daily
        assert caught.value.retry_after == (7.0 if headers else None)


async def test_truncated_output_is_invalid(vendor: tuple[Vendor, str]) -> None:
    fake, url = vendor
    fake.reply = lambda _: completion('{"action": "FOLL', finish="length")
    with pytest.raises(InvalidOutputError):
        await make_llm(url).complete_json("m", REQUEST, PlannerDecision)


# --- Deepgram live transcription ---------------------------------------------------------


def turn_info(event: str, index: int, text: str, confidence: float = 0.9) -> str:
    words = [{"word": w, "confidence": confidence} for w in text.split()]
    return json.dumps(
        {
            "type": "TurnInfo",
            "event": event,
            "turn_index": index,
            "transcript": text,
            "words": words,
            "end_of_turn_confidence": 0.5,
        }
    )


@asynccontextmanager
async def deepgram(handler: Any) -> AsyncIterator[tuple[DeepgramStt, list[ServerConnection]]]:
    connections: list[ServerConnection] = []

    async def wrapped(connection: ServerConnection) -> None:
        connections.append(connection)
        await connection.send(json.dumps({"type": "Connected", "request_id": "x", "sequence_id": 0}))
        await handler(connection)

    async with serve_websocket(wrapped, "127.0.0.1", 0) as server:
        port = next(iter(server.sockets)).getsockname()[1]
        yield (
            DeepgramStt(
                api_key="k",
                url=f"ws://127.0.0.1:{port}/v2/listen",
                model="flux-general-en",
                eot_threshold=0.8,
                eot_timeout_ms=6000,
                opt_out=True,
            ),
            connections,
        )


async def test_answer_spanning_several_turns_is_joined() -> None:
    async def handler(connection: ServerConnection) -> None:
        await connection.recv()
        await connection.send(turn_info("StartOfTurn", 0, "I"))
        await connection.send(turn_info("Update", 0, "I would use"))
        await connection.send(turn_info("EndOfTurn", 0, "I would use dropout."))
        await connection.send(turn_info("Update", 1, "And early", 0.5))
        controls = [json.loads(await connection.recv())["type"] for _ in range(2)]
        assert controls == ["ForceEndTurn", "CloseStream"]
        await connection.send(turn_info("EndOfTurn", 1, "And early stopping.", 0.6))
        await connection.close()

    async with deepgram(handler) as (provider, connections):
        stream = await provider.open_stream(["dropout", "early stopping"])
        await stream.send(b"\0" * 2560)
        partials = []
        async for event in stream.events():
            if event.kind == "partial":
                partials.append(event.text)
            if event.text.endswith("And early"):
                break
        result = await stream.finish()
        request = connections[0].request
        assert request is not None
        query = parse_qs(urlsplit(request.path).query)
        assert request.headers["Authorization"] == "Token k"
    assert partials[-1] == "I would use dropout. And early"
    assert result.text == "I would use dropout. And early stopping."
    assert result.confidence == pytest.approx((0.9 * 4 + 0.6 * 3) / 7)
    assert query["keyterm"] == ["dropout", "early stopping"]
    assert query["encoding"] == ["linear16"] and query["sample_rate"] == ["16000"]
    assert query["mip_opt_out"] == ["true"]


async def test_dropped_deepgram_connection_raises() -> None:
    async def handler(connection: ServerConnection) -> None:
        await connection.recv()
        connection.transport.abort()

    async with deepgram(handler) as (provider, _):
        stream = await provider.open_stream([])
        await stream.send(b"\0" * 2560)
        with pytest.raises(ProviderError):
            for _ in range(50):
                await asyncio.sleep(0.02)
                await stream.send(b"\0" * 2560)
        await stream.abort()


async def test_unreachable_deepgram_raises() -> None:
    provider = DeepgramStt(
        api_key="k", url="ws://127.0.0.1:1/", model="m", eot_threshold=0.8, eot_timeout_ms=1, opt_out=True
    )
    with pytest.raises(ProviderError):
        await provider.open_stream([])


# --- Groq speech -------------------------------------------------------------------------


async def test_groq_transcription_ignores_invented_text(vendor: tuple[Vendor, str]) -> None:
    fake, url = vendor
    fake.reply = lambda _: JSONResponse(
        {
            "text": "ignored",
            "segments": [
                {"text": " Use an index.", "start": 0, "end": 2, "avg_logprob": -0.1, "no_speech_prob": 0.01},
                {"text": " Thank you.", "start": 2, "end": 9, "avg_logprob": -1.1, "no_speech_prob": 0.9},
            ],
        }
    )
    provider = GroqStt(api_key="k", base_url=url, model="whisper-large-v3-turbo", language="en")
    result = await provider.transcribe(b"\0" * 32_000, ["B-tree"])
    assert result.text == "Use an index."
    assert result.confidence == pytest.approx(0.905, abs=0.001)
    path, form = fake.requests[0]
    assert path == "/audio/transcriptions" and "B-tree" in form["prompt"]
    assert (await provider.transcribe(b"\0" * 100, [])).text == ""
    assert len(fake.requests) == 1, "too short to be worth a request"


async def test_groq_voice_is_joined_from_short_requests(vendor: tuple[Vendor, str]) -> None:
    fake, url = vendor
    fake.reply = lambda _: Response(pcm_to_wav(b"\1\0" * 160), media_type="audio/wav")
    provider = GroqTts(api_key="k", base_url=url, model="orpheus", voice="hannah", timeout=5)
    clip = await provider.synthesize("This sentence is repeated to be long. " * 12)
    assert len(fake.requests) > 1
    assert all(len(body["input"]) <= 200 for _, body in fake.requests)
    with wave.open(io.BytesIO(clip.data)) as audio:
        assert audio.getnframes() == 160 * len(fake.requests)


# --- Deepgram voice and fallback ---------------------------------------------------------


async def test_deepgram_voice_request(vendor: tuple[Vendor, str]) -> None:
    fake, url = vendor
    fake.reply = lambda _: Response(b"mp3", media_type="audio/mpeg")
    provider = DeepgramTts(
        api_key="k", url=f"{url}/v1/speak", model="aura-2-thalia-en", opt_out=True, timeout=5
    )
    assert await provider.synthesize("Hello.") == AudioClip(b"mp3", "audio/mpeg")
    assert fake.query == {"model": "aura-2-thalia-en", "encoding": "mp3", "mip_opt_out": "true"}
    assert fake.authorization == "Token k"
    fake.reply = lambda _: Response(status_code=402)
    with pytest.raises(QuotaExceededError):
        await provider.synthesize("Hello.")


async def test_backup_voice_is_used_and_clips_are_cached(vendor: tuple[Vendor, str]) -> None:
    fake, url = vendor
    wav = pcm_to_wav(b"\0\0" * 10)

    def reply(request: Request) -> Response:
        if request.url.path == "/v1/speak":
            return Response(status_code=503)
        return Response(wav, media_type="audio/wav")

    fake.reply = reply
    voice = SpeechSynthesizer(
        [
            DeepgramTts(api_key="k", url=f"{url}/v1/speak", model="m", opt_out=True, timeout=5),
            GroqTts(api_key="k", base_url=url, model="m", voice="v", timeout=5),
        ]
    )
    for _ in range(2):
        assert (await voice.synthesize("key", "Hello.")).data == wav
    assert [path for path, _ in fake.requests] == ["/v1/speak", "/audio/speech"]
    await voice.close()


@pytest.mark.parametrize(
    ("options", "expected"),
    [
        ({"inference_mode": "mock"}, ["mock"]),
        ({"groq_api_key": "k", "deepgram_api_key": "k"}, ["deepgram", "groq"]),
        ({"groq_api_key": "k"}, ["groq"]),
        ({"groq_api_key": "k", "deepgram_api_key": "k", "stt_fallback_provider": "none"}, ["deepgram"]),
        ({}, []),
    ],
)
def test_speech_providers_follow_settings(options: dict[str, Any], expected: list[str]) -> None:
    settings: Settings = make_settings(**{"inference_mode": "live", **options})
    assert [p.name for p in build_stt(settings)] == expected
    if "stt_fallback_provider" not in options:
        assert [p.name for p in build_tts(settings)] == expected
