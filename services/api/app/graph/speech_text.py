"""Shapes generated text into something an interviewer would say aloud."""

from __future__ import annotations

import re

MIN_WORDS = 4
MAX_WORDS = 110


def speakable(text: str) -> str:
    """Remove markdown and collapse whitespace."""
    text = re.sub(r"[*_`#>]+", "", text)
    text = re.sub(r"^\s*(?:[-•]|\d+[.)])\s+", "", text, flags=re.MULTILINE)
    return " ".join(text.split()).strip().strip('"“”')


def end_of_first_question(text: str) -> int | None:
    """Index just past the first question, or None if no question has ended yet.

    Very short questions ("Right?") are conversational tags, not the interview question.
    """
    start = 0
    for match in re.finditer(r"[.!?]+[\"”']?(?=\s|$)", text):
        sentence = text[start : match.end()]
        if "?" in match.group() and len(sentence.split()) >= MIN_WORDS:
            return match.end()
        start = match.end()
    return None


def one_question(text: str) -> str:
    """Keep everything up to and including the first question."""
    clean = speakable(text)
    end = end_of_first_question(clean)
    return clean[:end].strip() if end else clean


def is_usable(text: str) -> bool:
    return MIN_WORDS <= len(text.split()) <= MAX_WORDS
