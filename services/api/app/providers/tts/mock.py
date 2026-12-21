"""Plays a short, quiet chime instead of speech. Used in tests and demo mode only."""

from __future__ import annotations

import math
import struct

from app.providers.stt.base import SAMPLE_RATE, pcm_to_wav
from app.providers.tts.base import AudioClip


class MockTts:
    name = "mock"

    async def synthesize(self, text: str) -> AudioClip:
        count = SAMPLE_RATE // 2
        samples = (
            int(2_500 * (1 - i / count) * math.sin(2 * math.pi * 440 * i / SAMPLE_RATE)) for i in range(count)
        )
        return AudioClip(pcm_to_wav(b"".join(struct.pack("<h", s) for s in samples)), "audio/wav")

    async def close(self) -> None:
        return None
