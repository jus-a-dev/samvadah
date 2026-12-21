"""Scores and evidence checks. Arithmetic is done here, never by the language model."""

from __future__ import annotations

import re
from typing import Any

from app.schemas.enums import AnswerStatus
from app.schemas.llm import DIMENSIONS, AnswerEvaluationResult

WEIGHTS: dict[str, float] = {
    "correctness": 0.30,
    "conceptual_depth": 0.25,
    "practical_application": 0.20,
    "problem_solving": 0.15,
    "communication": 0.10,
}
assert set(WEIGHTS) == set(DIMENSIONS)


def quote_is_in(answer: str, quote: str) -> bool:
    """True when the quote really occurs in the answer, ignoring case and punctuation."""
    wanted = " ".join(re.findall(r"\w+", quote.lower()))
    return bool(wanted) and wanted in " ".join(re.findall(r"\w+", answer.lower()))


def clean_evaluation(result: AnswerEvaluationResult, answer: str) -> dict[str, dict[str, Any]]:
    """Dimension scores ready to store. Quotes that are not in the answer are removed."""
    dimensions: dict[str, dict[str, Any]] = {}
    for name in DIMENSIONS:
        dimension = result.dimension(name)
        applicable = dimension.applicable and dimension.score is not None
        # Models often join two quotes with an ellipsis; keep it only if every piece is real.
        pieces = [p for p in re.split(r"\.{3}|…", dimension.evidence) if re.search(r"\w", p)]
        verified = bool(pieces) and all(quote_is_in(answer, piece) for piece in pieces)
        dimensions[name] = {
            "applicable": applicable,
            "score": dimension.score if applicable else None,
            "explanation": dimension.explanation,
            "evidence": dimension.evidence.strip(" \"'“”") if verified else "",
            "gaps": [gap for gap in dimension.gaps if gap][:2] if applicable else [],
        }
    return dimensions


def answer_score(status: AnswerStatus, dimensions: dict[str, dict[str, Any]]) -> float | None:
    """Weighted mean of the dimensions that applied. An unintelligible answer has no score."""
    if status is AnswerStatus.UNCLEAR:
        return None
    return weighted_mean({name: value["score"] for name, value in dimensions.items()})


def weighted_mean(scores: dict[str, float | int | None]) -> float | None:
    present = {name: score for name, score in scores.items() if score is not None}
    if not present:
        return None
    total = sum(WEIGHTS[name] for name in present)
    return round(sum(WEIGHTS[name] * score for name, score in present.items()) / total, 2)


def mean(values: list[float]) -> float | None:
    return round(sum(values) / len(values), 2) if values else None
