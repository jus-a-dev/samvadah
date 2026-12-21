"""The WebSocket used during an interview."""

from __future__ import annotations

import asyncio
import json
import math
import struct
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import pytest
from sqlalchemy import select
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed

from app.db import repository as repo
from app.db.models import CandidateResponse, InterviewSession, Transcript
from app.providers.errors import ProviderError
from app.providers.stt.base import BYTES_PER_SECOND, BufferedStream, TranscriptResult
from app.providers.stt.mock import MockStt
from app.services.speech import SpeechRecognizer

from .conftest import ORIGIN, STRONG, Api, ApiFactory

CHUNK = BYTES_PER_SECOND * 80 // 1000


def tone(seconds: float, volume: int = 8_000) -> bytes:
    count = int(16_000 * seconds)
    return b"".join(struct.pack("<h", int(volume * math.sin(i / 8))) for i in range(count))


class Browser:
    def __init__(self, connection: ClientConnection) -> None:
        self._connection = connection
        self.seen: list[dict[str, Any]] = []

    async def send(self, kind: str, **data: Any) -> None:
        await self._connection.send(json.dumps({"type": kind, **data}))

    async def speak(self, pcm: bytes, *, delay: float = 0) -> None:
        for start in range(0, len(pcm), CHUNK):
            await self._connection.send(pcm[start : start + CHUNK])
            await asyncio.sleep(delay)

    async def wait_for(self, kind: str, timeout: float = 10, **match: Any) -> dict[str, Any]:
        """Read events until one matches, keeping everything read in `seen`."""
        async with asyncio.timeout(timeout):
            while True:
                event = json.loads(await self._connection.recv())
                self.seen.append(event)
                if event["type"] == kind and all(event.get(k) == v for k, v in match.items()):
                    return event

    async def open_question(self, turn: int, timeout: float = 10) -> dict[str, Any]:
        while True:
            state = (await self.wait_for("state", timeout))["interview"]
            if state["open_turn"] == turn:
                return state

    def kinds(self) -> list[str]:
        return [event["type"] for event in self.seen]


@asynccontextmanager
async def browser(api: Api, interview_id: str, **options: Any) -> AsyncIterator[Browser]:
    headers = {"Cookie": options.get("cookie", api.cookie_header)}
    url = f"ws://{api.host}/api/ws/interviews/{interview_id}"
    async with connect(
        url, additional_headers=headers, origin=options.get("origin", ORIGIN), proxy=None
    ) as connection:
        yield Browser(connection)


async def test_spoken_interview_turn(api: Api) -> None:
    interview = await api.begin()
    async with browser(api, interview["id"]) as page:
        state = await page.open_question(0)
        assert state["remaining_seconds"] <= 600
        await page.send("listen_start", turn_index=0)
        await page.wait_for("listening_started")
        await page.speak(tone(4))
        await page.wait_for("transcript_partial")
        await page.send("listen_stop")
        await page.wait_for("audio_received")
        heard = await page.wait_for("transcription_completed")
        assert heard["text"].startswith("This is a demo transcript")
        assert not heard["low_confidence"] and heard["auto_submit_seconds"] > 0

        corrected = heard["text"] + " Corrected by the candidate."
        await page.send("submit", turn_index=0, text=corrected, source="voice")
        await page.wait_for("answer_evaluated")
        await page.wait_for("next_question_generated", turn_index=1)
        speaking = await page.wait_for("interviewer_speaking", turn_index=1)
        assert speaking["audio_available"]
        await page.open_question(1)
        assert "question_delta" in page.kinds()
        assert "score" not in json.dumps(page.seen)

    clip = await api.http.get(f"/interviews/{interview['id']}/questions/1/audio")
    assert clip.content.startswith(b"RIFF")
    async with api.container.sessions() as db:
        transcript = await db.scalar(select(Transcript))
        response = await db.scalar(select(CandidateResponse))
    assert transcript is not None and response is not None
    assert transcript.raw_text == heard["text"]
    assert transcript.corrected and response.text == corrected and response.source == "voice"
    assert transcript.audio_path is None


async def test_long_silence_counts_down_then_finishes(make_api: ApiFactory) -> None:
    api = await make_api(answer_silence_seconds=0.4, answer_countdown_seconds=2)
    interview = await api.begin()
    async with browser(api, interview["id"]) as page:
        await page.open_question(0)
        await page.send("listen_start", turn_index=0)
        await page.wait_for("listening_started")
        await page.speak(tone(2))
        await page.wait_for("silence_countdown", seconds=2)
        await page.speak(tone(1))
        await page.wait_for("silence_cancelled")
        await page.wait_for("silence_countdown", seconds=1)
        await page.wait_for("transcription_completed")


async def test_thinking_time_before_speaking_never_ends_the_answer(make_api: ApiFactory) -> None:
    api = await make_api(answer_silence_seconds=0.2, answer_countdown_seconds=1)
    interview = await api.begin()
    async with browser(api, interview["id"]) as page:
        await page.open_question(0)
        await page.send("listen_start", turn_index=0)
        await page.wait_for("listening_started")
        with pytest.raises(TimeoutError):
            await page.wait_for("transcription_completed", timeout=2)
        assert "silence_countdown" not in page.kinds()


async def test_automatic_finish_can_be_turned_off(make_api: ApiFactory) -> None:
    api = await make_api(answer_silence_seconds=0.2, answer_countdown_seconds=1)
    interview = await api.begin()
    async with browser(api, interview["id"]) as page:
        await page.open_question(0)
        await page.send("auto_finish", enabled=False)
        await page.send("listen_start", turn_index=0)
        await page.wait_for("listening_started")
        await page.speak(tone(1))
        with pytest.raises(TimeoutError):
            await page.wait_for("transcription_completed", timeout=2)


class BreakingStt(MockStt):
    """Accepts a stream that fails after some audio, like a dropped connection."""

    name = "breaking"

    async def open_stream(self, keyterms: Any) -> Any:
        stream = await super().open_stream(keyterms)
        original, count = stream.send, 0

        async def send(pcm: bytes) -> None:
            nonlocal count
            count += 1
            if count > 5:
                raise ProviderError("connection lost")
            await original(pcm)

        stream.send = send  # type: ignore[method-assign]
        return stream


class BackupStt(MockStt):
    name = "backup"

    def __init__(self, confidence: float = 0.9) -> None:
        self.received = 0
        self.confidence = confidence

    async def open_stream(self, keyterms: Any) -> Any:
        return BufferedStream(self, keyterms)

    async def transcribe(self, pcm: bytes, keyterms: Any) -> TranscriptResult:
        self.received = len(pcm)
        return TranscriptResult("Recovered from the full recording", self.confidence, self.name)


def use_stt(api: Api, *providers: Any) -> None:
    api.container.recognizer = SpeechRecognizer(providers)


async def test_lost_transcription_is_recovered_from_the_recording(api: Api) -> None:
    backup = BackupStt()
    use_stt(api, BreakingStt(), backup)
    interview = await api.begin()
    async with browser(api, interview["id"]) as page:
        await page.open_question(0)
        await page.send("listen_start", turn_index=0)
        await page.wait_for("listening_started")
        audio = tone(2)
        await page.speak(audio)
        await page.send("listen_stop")
        heard = await page.wait_for("transcription_completed")
    assert heard["text"] == "Recovered from the full recording"
    assert backup.received == len(audio)


async def test_silence_still_ends_the_answer_after_live_transcription_drops(make_api: ApiFactory) -> None:
    api = await make_api(answer_silence_seconds=0.5, answer_countdown_seconds=1)

    class SilentBreakingStt(BreakingStt):
        """Reports speech itself but breaks before reporting any."""

        async def open_stream(self, keyterms: Any) -> Any:
            stream = await super().open_stream(keyterms)
            stream.detects_speech = True
            return stream

    use_stt(api, SilentBreakingStt(), BackupStt())
    interview = await api.begin()
    async with browser(api, interview["id"]) as page:
        await page.open_question(0)
        await page.send("listen_start", turn_index=0)
        await page.wait_for("listening_started")
        await page.speak(tone(1), delay=0.01)
        await page.speak(tone(2, volume=60), delay=0.05)
        assert (await page.wait_for("transcription_completed", timeout=5))["text"].startswith("Recovered")


async def test_volume_detection_finishes_answers_without_live_transcription(make_api: ApiFactory) -> None:
    api = await make_api(answer_silence_seconds=0.5, answer_countdown_seconds=1)
    use_stt(api, BackupStt())
    interview = await api.begin()
    async with browser(api, interview["id"]) as page:
        await page.open_question(0)
        await page.send("listen_start", turn_index=0)
        await page.wait_for("listening_started")
        await page.speak(tone(1), delay=0.01)
        await page.speak(tone(2, volume=60), delay=0.05)
        await page.wait_for("transcription_completed", timeout=5)


async def test_doubtful_transcript_waits_for_the_candidate(api: Api) -> None:
    use_stt(api, BackupStt(confidence=0.3))
    interview = await api.begin()
    async with browser(api, interview["id"]) as page:
        await page.open_question(0)
        await page.send("listen_start", turn_index=0)
        await page.wait_for("listening_started")
        await page.speak(tone(1))
        await page.send("listen_stop")
        heard = await page.wait_for("transcription_completed")
        assert heard["low_confidence"] and heard["auto_submit_seconds"] == 0
    async with browser(api, interview["id"]) as page:
        state = await page.open_question(0)
        assert state["pending_transcript"]["text"] == heard["text"], "lost after a page reload"


async def test_typing_works_when_no_transcription_is_available(api: Api) -> None:
    use_stt(api)
    interview = await api.begin()
    async with browser(api, interview["id"]) as page:
        await page.open_question(0)
        await page.send("listen_start", turn_index=0)
        assert (await page.wait_for("error"))["code"] == "voice_unavailable"
        await page.send("submit", turn_index=0, text=STRONG, source="text")
        await page.open_question(1)


async def test_missing_voice_still_shows_the_question(api: Api) -> None:
    interview = await api.begin()
    api.container.synthesizer._providers = []
    async with browser(api, interview["id"]) as page:
        await page.open_question(0)
        await page.send("submit", turn_index=0, text=STRONG, source="text")
        assert not (await page.wait_for("interviewer_speaking", turn_index=1))["audio_available"]
        await page.open_question(1)
    assert (await api.http.get(f"/interviews/{interview['id']}/questions/1/audio")).status_code == 503


async def test_audio_is_kept_only_when_configured_and_can_be_deleted(
    make_api: ApiFactory, tmp_path: Any
) -> None:
    api = await make_api(audio_retention_hours=1, audio_dir=tmp_path)
    interview = await api.begin()
    async with browser(api, interview["id"]) as page:
        await page.open_question(0)
        await page.send("listen_start", turn_index=0)
        await page.wait_for("listening_started")
        await page.speak(tone(1))
        await page.send("listen_stop")
        await page.wait_for("transcription_completed")
    assert (tmp_path / interview["id"] / "0.wav").is_file()
    assert (await api.http.get(f"/interviews/{interview['id']}")).json()["has_audio"]
    assert (await api.http.delete(f"/interviews/{interview['id']}/audio")).status_code == 204
    assert list(tmp_path.iterdir()) == []


async def test_clock_stops_while_disconnected(api: Api) -> None:
    interview = await api.begin()

    async def stored() -> InterviewSession:
        async with api.container.sessions() as db:
            session = await db.get(InterviewSession, uuid.UUID(interview["id"]))
            assert session is not None
            return session

    async with browser(api, interview["id"]) as page:
        await page.open_question(0)
        assert (await stored()).clock_started_at is not None
        await asyncio.sleep(0.3)
    for _ in range(50):
        if (await stored()).clock_started_at is None:
            break
        await asyncio.sleep(0.02)
    paused = await stored()
    assert paused.clock_started_at is None and paused.active_seconds >= 0.3
    async with browser(api, interview["id"]) as page:
        await page.open_question(0)
        assert (await stored()).clock_started_at is not None


async def test_skip_and_end_from_the_browser(api: Api) -> None:
    interview = await api.begin()
    async with browser(api, interview["id"]) as page:
        await page.open_question(0)
        await page.send("skip", turn_index=0)
        await page.open_question(1)
        await page.send("end")
        await page.wait_for("interview_completed")
        await page.wait_for("report_ready")


async def test_failed_step_is_reported_and_can_be_retried(api: Api, monkeypatch: pytest.MonkeyPatch) -> None:
    """A database or programming error, unlike a provider outage, stops the step."""
    interview = await api.begin()
    working = repo.save_question

    async def broken(*_: Any, **__: Any) -> Any:
        raise RuntimeError("secret internal detail")

    async with browser(api, interview["id"]) as page:
        await page.open_question(0)
        monkeypatch.setattr(repo, "save_question", broken)
        await page.send("submit", turn_index=0, text=STRONG, source="text")
        assert "secret" not in (await page.wait_for("error", code="step_failed"))["message"]
        failed = (await page.wait_for("state"))["interview"]
        assert failed["error"] and failed["open_turn"] is None
        monkeypatch.setattr(repo, "save_question", working)
        await page.send("retry")
        recovered = await page.open_question(1)
        assert recovered["error"] is None
        assert recovered["turns"][0]["answer"] == STRONG


async def test_bad_messages_are_reported_without_disconnecting(api: Api) -> None:
    interview = await api.begin()
    async with browser(api, interview["id"]) as page:
        await page.open_question(0)
        await page.send("make_me_a_sandwich")
        assert (await page.wait_for("error"))["code"] == "invalid_message"
        await page.send("listen_start", turn_index=7)
        assert (await page.wait_for("error"))["code"] == "invalid_state"
        await page.send("submit", turn_index=5, text="hello there", source="text")
        assert (await page.wait_for("error"))["code"] == "invalid_state"


@pytest.mark.parametrize(
    ("options", "code"), [({"origin": "https://evil.example"}, 4403), ({"cookie": ""}, 4404)]
)
async def test_connections_are_restricted(api: Api, options: dict[str, Any], code: int) -> None:
    interview = await api.begin()
    async with browser(api, interview["id"], **options) as page:
        with pytest.raises(ConnectionClosed) as caught:
            await page.wait_for("state")
    assert caught.value.rcvd is not None and caught.value.rcvd.code == code
