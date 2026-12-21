"""Relational schema.

An interview session owns its plan, questions, responses, transcripts, evaluations and
report, and deleting the session deletes all of them. Questions are unique per
(session, turn), which is what makes graph nodes safe to re-run after a crash.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    type_annotation_map = {dict[str, Any]: JSONB, list[Any]: JSONB, list[str]: JSONB}


class IdMixin:
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


def _user_fk() -> Mapped[uuid.UUID]:
    return mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)


def _session_fk(**kwargs: Any) -> Mapped[uuid.UUID]:
    return mapped_column(ForeignKey("interview_sessions.id", ondelete="CASCADE"), **kwargs)


class User(IdMixin, Base):
    """An anonymous browser, identified by a signed cookie."""

    __tablename__ = "users"
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CandidateProfile(IdMixin, Base):
    __tablename__ = "candidate_profiles"
    user_id: Mapped[uuid.UUID] = _user_fk()
    name: Mapped[str] = mapped_column(String(120))
    target_role: Mapped[str] = mapped_column(String(160))
    experience_level: Mapped[str] = mapped_column(String(32))


class Resume(IdMixin, Base):
    """Extracted text only. The uploaded PDF is discarded after parsing."""

    __tablename__ = "resumes"
    user_id: Mapped[uuid.UUID] = _user_fk()
    filename: Mapped[str] = mapped_column(String(255))
    sha256: Mapped[str] = mapped_column(String(64))
    page_count: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)


class JobDescription(IdMixin, Base):
    __tablename__ = "job_descriptions"
    user_id: Mapped[uuid.UUID] = _user_fk()
    text: Mapped[str] = mapped_column(Text)


class InterviewConfiguration(IdMixin, Base):
    __tablename__ = "interview_configurations"
    user_id: Mapped[uuid.UUID] = _user_fk()
    profile_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("candidate_profiles.id", ondelete="CASCADE"))
    resume_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("resumes.id", ondelete="SET NULL"))
    job_description_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("job_descriptions.id", ondelete="SET NULL")
    )
    interview_type: Mapped[str] = mapped_column(String(32))
    subjects: Mapped[list[str]] = mapped_column(default=list)
    custom_focus: Mapped[str] = mapped_column(Text, default="")
    duration_minutes: Mapped[int] = mapped_column(Integer)
    difficulty: Mapped[str] = mapped_column(String(16))
    language: Mapped[str] = mapped_column(String(8), default="en")

    profile: Mapped[CandidateProfile] = relationship(lazy="joined")
    resume: Mapped[Resume | None] = relationship(lazy="joined")
    job_description: Mapped[JobDescription | None] = relationship(lazy="joined")


class InterviewSession(IdMixin, Base):
    __tablename__ = "interview_sessions"
    user_id: Mapped[uuid.UUID] = _user_fk()
    configuration_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("interview_configurations.id", ondelete="CASCADE")
    )
    status: Mapped[str] = mapped_column(String(24), default="created", index=True)
    stage: Mapped[str] = mapped_column(String(160), default="")
    current_difficulty: Mapped[int] = mapped_column(Integer, default=2)
    inference_mode: Mapped[str] = mapped_column(String(8), default="live")
    # The clock counts only while a candidate is connected.
    active_seconds: Mapped[float] = mapped_column(Float, default=0.0)
    clock_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    consented_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    end_reason: Mapped[str | None] = mapped_column(String(32))
    error: Mapped[str | None] = mapped_column(Text)

    configuration: Mapped[InterviewConfiguration] = relationship(lazy="joined")


class InterviewPlan(IdMixin, Base):
    __tablename__ = "interview_plans"
    session_id: Mapped[uuid.UUID] = _session_fk(unique=True)
    plan: Mapped[dict[str, Any]]
    document_analysis: Mapped[dict[str, Any] | None]
    prompt_version: Mapped[str] = mapped_column(String(16))


class InterviewQuestion(IdMixin, Base):
    __tablename__ = "interview_questions"
    __table_args__ = (UniqueConstraint("session_id", "turn_index"),)
    session_id: Mapped[uuid.UUID] = _session_fk(index=True)
    turn_index: Mapped[int] = mapped_column(Integer)
    topic: Mapped[str] = mapped_column(String(160))
    stage_kind: Mapped[str] = mapped_column(String(16))
    difficulty: Mapped[int] = mapped_column(Integer)
    action: Mapped[str] = mapped_column(String(32))
    text: Mapped[str] = mapped_column(Text)
    objective: Mapped[str] = mapped_column(Text, default="")
    decision_summary: Mapped[str] = mapped_column(Text, default="")
    policy_notes: Mapped[list[str]] = mapped_column(default=list)

    response: Mapped[CandidateResponse | None] = relationship(back_populates="question", lazy="selectin")
    transcript: Mapped[Transcript | None] = relationship(lazy="selectin")


class CandidateResponse(IdMixin, Base):
    __tablename__ = "candidate_responses"
    session_id: Mapped[uuid.UUID] = _session_fk(index=True)
    question_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("interview_questions.id", ondelete="CASCADE"), unique=True
    )
    text: Mapped[str] = mapped_column(Text, default="")
    source: Mapped[str] = mapped_column(String(8))
    skipped: Mapped[bool] = mapped_column(Boolean, default=False)

    question: Mapped[InterviewQuestion] = relationship(back_populates="response")
    evaluation: Mapped[AnswerEvaluation | None] = relationship(lazy="selectin")


class Transcript(IdMixin, Base):
    """What the speech service heard, kept separate from what the candidate submitted."""

    __tablename__ = "transcripts"
    session_id: Mapped[uuid.UUID] = _session_fk(index=True)
    question_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("interview_questions.id", ondelete="CASCADE"), unique=True
    )
    raw_text: Mapped[str] = mapped_column(Text)
    corrected: Mapped[bool] = mapped_column(Boolean, default=False)
    confidence: Mapped[float | None] = mapped_column(Float)
    low_confidence: Mapped[bool] = mapped_column(Boolean, default=False)
    provider: Mapped[str] = mapped_column(String(32))
    duration_seconds: Mapped[float] = mapped_column(Float, default=0.0)
    audio_path: Mapped[str | None] = mapped_column(Text)


class AnswerEvaluation(IdMixin, Base):
    __tablename__ = "answer_evaluations"
    session_id: Mapped[uuid.UUID] = _session_fk(index=True)
    response_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("candidate_responses.id", ondelete="CASCADE"), unique=True
    )
    answer_status: Mapped[str] = mapped_column(String(16))
    summary: Mapped[str] = mapped_column(Text, default="")
    dimensions: Mapped[dict[str, Any]]
    score: Mapped[float | None] = mapped_column(Float)
    needs_review: Mapped[bool] = mapped_column(Boolean, default=False)
    prompt_version: Mapped[str] = mapped_column(String(16))
    model: Mapped[str] = mapped_column(String(80))


class InterviewReport(IdMixin, Base):
    __tablename__ = "interview_reports"
    session_id: Mapped[uuid.UUID] = _session_fk(unique=True)
    overall_score: Mapped[float | None] = mapped_column(Float)
    data: Mapped[dict[str, Any]]


class LlmUsage(IdMixin, Base):
    """One row per language model call, used to stay inside daily free-plan limits."""

    __tablename__ = "llm_usage"
    __table_args__ = (Index("ix_llm_usage_model_created", "model", "created_at"),)
    session_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("interview_sessions.id", ondelete="SET NULL")
    )
    model: Mapped[str] = mapped_column(String(80))
    role: Mapped[str] = mapped_column(String(32))
    prompt_tokens: Mapped[int] = mapped_column(Integer)
    completion_tokens: Mapped[int] = mapped_column(Integer)
    latency_ms: Mapped[int] = mapped_column(Integer)
