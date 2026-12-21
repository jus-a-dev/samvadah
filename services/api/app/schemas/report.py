"""The stored and published interview report."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel

from app.schemas.llm import LearningTopic

DISCLAIMER = (
    "Scores are AI-generated, indicative assessments based only on what was said in this interview. "
    "They are not hiring decisions and can be wrong."
)


class DimensionReport(BaseModel):
    score: int | None
    explanation: str
    evidence: str
    gaps: list[str]


class AnswerReport(BaseModel):
    turn_index: int
    question: str
    difficulty: int
    answer: str
    source: str
    skipped: bool
    corrected: bool
    needs_review: bool
    status: str | None
    summary: str
    score: float | None
    dimensions: dict[str, DimensionReport]


class TopicReport(BaseModel):
    topic: str
    score: float | None
    strengths: list[str]
    improvements: list[str]
    answers: list[AnswerReport]


class CompetencyReport(BaseModel):
    key: str
    label: str
    score: float | None
    answers_counted: int


class Recommendations(BaseModel):
    concepts_to_revise: list[str]
    learning_topics: list[LearningTopic]
    practice_questions: list[str]
    strengths_to_build_on: list[str]


class InterviewReportData(BaseModel):
    candidate_name: str
    target_role: str
    interview_type: str
    interview_date: datetime
    configured_minutes: int
    actual_minutes: float
    completion_status: str
    demo: bool
    disclaimer: str = DISCLAIMER

    overall_score: float | None
    performance_summary: str
    # False when the written summary could not be generated; scores are still complete.
    narrative_available: bool
    questions_asked: int
    questions_answered: int
    questions_skipped: int
    answers_flagged: int
    answers_unevaluated: int

    topics: list[TopicReport]
    competencies: list[CompetencyReport]
    recommendations: Recommendations
    # Unscored parts of the conversation, such as the introduction.
    unscored: list[AnswerReport]
