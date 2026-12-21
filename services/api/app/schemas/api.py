"""Request and response bodies for the public API.

Responses never include planned questions, evaluation criteria or scores while an interview
is running, because the candidate can read everything the browser receives.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.schemas.enums import DifficultyMode, ExperienceLevel, InterviewType, SessionStatus

ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Subject = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
AnswerText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=12_000)]


class RequestBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ResumeOut(BaseModel):
    id: uuid.UUID
    filename: str
    page_count: int
    characters: int
    # True when only the first part of a long resume is used for planning.
    truncated: bool


class JobDescriptionIn(RequestBody):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=20, max_length=20_000)]


class JobDescriptionOut(BaseModel):
    id: uuid.UUID
    characters: int
    truncated: bool


class InterviewCreate(RequestBody):
    candidate_name: ShortText
    target_role: ShortText
    experience_level: ExperienceLevel
    interview_type: InterviewType
    subjects: list[Subject] = Field(default_factory=list, max_length=8)
    custom_focus: Annotated[str, StringConstraints(strip_whitespace=True, max_length=1_000)] = ""
    duration_minutes: int = Field(ge=5, le=60)
    difficulty: DifficultyMode = DifficultyMode.ADAPTIVE
    language: Literal["en"] = "en"
    resume_id: uuid.UUID | None = None
    job_description_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _check_type(self) -> InterviewCreate:
        if self.interview_type is InterviewType.RESUME and self.resume_id is None:
            raise ValueError("A resume-based interview needs an uploaded resume")
        if self.interview_type is InterviewType.CUSTOM and not (self.custom_focus or self.subjects):
            raise ValueError("A custom interview needs subjects or a description of its focus")
        return self


class StageOut(BaseModel):
    name: str
    kind: str
    duration_minutes: float
    objective: str


class QuestionOut(BaseModel):
    turn_index: int
    text: str
    stage: str


class TurnOut(QuestionOut):
    answer: str | None
    skipped: bool


class PendingTranscript(BaseModel):
    text: str
    confidence: float | None
    low_confidence: bool


class InterviewOut(BaseModel):
    id: uuid.UUID
    status: SessionStatus
    candidate_name: str
    target_role: str
    interview_type: InterviewType
    interview_type_label: str
    difficulty: DifficultyMode
    duration_minutes: int
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    end_reason: str | None
    demo: bool
    error: str | None
    stages: list[StageOut]
    current_stage: str
    remaining_seconds: int
    # True while the interviewer is preparing the next question.
    thinking: bool
    # The turn whose answer is awaited, if any.
    open_turn: int | None
    turns: list[TurnOut]
    pending_transcript: PendingTranscript | None
    has_audio: bool


class InterviewSummary(BaseModel):
    id: uuid.UUID
    status: SessionStatus
    target_role: str
    interview_type_label: str
    duration_minutes: int
    created_at: datetime
    questions: int
    overall_score: float | None
    demo: bool


class StartIn(RequestBody):
    consent: Literal[True]


class ResponseIn(RequestBody):
    turn_index: int = Field(ge=0)
    text: AnswerText = ""
    skipped: bool = False

    @model_validator(mode="after")
    def _check_text(self) -> ResponseIn:
        if not self.skipped and not self.text:
            raise ValueError("Write an answer or skip the question")
        return self


class QuotaOut(BaseModel):
    requests_left_today: int | None
    tokens_left_today: int | None
    # Whether a full interview of the requested length is likely to fit.
    enough: bool
    estimated_requests: int


class AppConfigOut(BaseModel):
    demo: bool
    missing_keys: list[str]
    voice_input: bool
    voice_output: bool
    resume_max_bytes: int
    resume_max_pages: int
    audio_retention_hours: int
    interview_retention_days: int
    services: list[str]


# --- WebSocket messages sent by the browser ---------------------------------------------


class ListenStart(RequestBody):
    type: Literal["listen_start"]
    turn_index: int = Field(ge=0)


class ListenStop(RequestBody):
    type: Literal["listen_stop"]


class ListenCancel(RequestBody):
    type: Literal["listen_cancel"]


class AutoFinish(RequestBody):
    type: Literal["auto_finish"]
    enabled: bool


class SubmitAnswer(RequestBody):
    type: Literal["submit"]
    turn_index: int = Field(ge=0)
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=12_000)]
    source: Literal["voice", "text"]


class SkipQuestion(RequestBody):
    type: Literal["skip"]
    turn_index: int = Field(ge=0)


class EndInterview(RequestBody):
    type: Literal["end"]


class Retry(RequestBody):
    type: Literal["retry"]


ClientMessage = Annotated[
    ListenStart | ListenStop | ListenCancel | AutoFinish | SubmitAnswer | SkipQuestion | EndInterview | Retry,
    Field(discriminator="type"),
]
