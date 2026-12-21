"""Text-to-speech interface. Implement `TtsProvider` to add another voice service."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class AudioClip:
    data: bytes
    media_type: str


class TtsProvider(Protocol):
    name: str

    async def synthesize(self, text: str) -> AudioClip: ...

    async def close(self) -> None: ...


def split_text(text: str, limit: int) -> list[str]:
    """Split into chunks of at most `limit` characters, at sentence ends, then commas, then spaces."""
    chunks: list[str] = []
    remaining = " ".join(text.split())
    while len(remaining) > limit:
        window = remaining[: limit + 1]
        cut = 0
        for pattern in (r"[.!?](?=\s)", r"[,;:](?=\s)", r"\s"):
            matches = list(re.finditer(pattern, window))
            if matches:
                cut = matches[-1].end()
                break
        cut = min(cut or limit, limit)
        chunks.append(remaining[:cut].strip())
        remaining = remaining[cut:].strip()
    if remaining:
        chunks.append(remaining)
    return chunks
