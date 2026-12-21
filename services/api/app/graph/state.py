"""State carried through the interview graph and saved after every step.

Only JSON-compatible values are stored, so checkpoints stay readable across versions.
"""

from __future__ import annotations

from typing import Any, TypedDict


class Turn(TypedDict):
    turn_index: int
    topic: str
    stage_kind: str
    difficulty: int
    action: str
    question: str
    draft_question: str
    answer: str
    skipped: bool
    status: str | None
    score: float | None
    dimensions: dict[str, int | None]
    needs_review: bool
    summary: str
    gaps: list[str]


class NextQuestion(TypedDict):
    """The policy-approved decision about what to ask next."""

    action: str
    topic: str
    stage_kind: str
    difficulty: int
    question: str
    objective: str
    summary: str
    notes: list[str]


class SubmittedAnswer(TypedDict):
    text: str
    source: str
    skipped: bool
    end_requested: bool


class InterviewState(TypedDict, total=False):
    session_id: str
    profile: dict[str, Any]
    config: dict[str, Any]
    resume_text: str
    job_description: str
    difficulty_range: list[int]
    documents: dict[str, Any] | None
    plan: dict[str, Any]
    difficulty: int
    turn_index: int
    question: str
    decision: NextQuestion
    answer: SubmittedAnswer
    turns: list[Turn]
    end_reason: str | None
