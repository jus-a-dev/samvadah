"""Creates interviews and describes them for the browser."""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db import repository as repo
from app.db.models import (
    CandidateProfile,
    InterviewConfiguration,
    InterviewQuestion,
    InterviewSession,
    JobDescription,
    Resume,
)
from app.graph.planning import assessment_stage_count
from app.graph.runner import InterviewRunner
from app.schemas.api import (
    InterviewCreate,
    InterviewOut,
    PendingTranscript,
    QuotaOut,
    StageOut,
    TurnOut,
)
from app.schemas.enums import INTERVIEW_TYPE_LABELS, DifficultyMode, InterviewType, SessionStatus
from app.services import clock
from app.services.llm_service import LLMService

MAX_KEYTERMS = 40


class NotFoundError(LookupError):
    """Something the request refers to does not exist or belongs to someone else."""


async def create_interview(
    db: AsyncSession, user_id: uuid.UUID, body: InterviewCreate, settings: Settings
) -> InterviewSession:
    if body.resume_id:
        resume = await db.get(Resume, body.resume_id)
        if resume is None or resume.user_id != user_id:
            raise NotFoundError("Resume not found")
    if body.job_description_id:
        job = await db.get(JobDescription, body.job_description_id)
        if job is None or job.user_id != user_id:
            raise NotFoundError("Job description not found")
    profile = CandidateProfile(
        user_id=user_id,
        name=body.candidate_name,
        target_role=body.target_role,
        experience_level=body.experience_level.value,
    )
    db.add(profile)
    await db.flush()
    configuration = InterviewConfiguration(
        user_id=user_id,
        profile_id=profile.id,
        resume_id=body.resume_id,
        job_description_id=body.job_description_id,
        interview_type=body.interview_type.value,
        subjects=list(dict.fromkeys(body.subjects)),
        custom_focus=body.custom_focus,
        duration_minutes=body.duration_minutes,
        difficulty=body.difficulty.value,
        language=body.language,
    )
    db.add(configuration)
    await db.flush()
    session = InterviewSession(
        user_id=user_id,
        configuration_id=configuration.id,
        status=SessionStatus.CREATED,
        inference_mode=settings.inference_mode,
    )
    db.add(session)
    await db.commit()
    created = await repo.get_session(db, session.id)
    assert created is not None
    return created


async def describe_interview(
    db: AsyncSession, session: InterviewSession, runner: InterviewRunner
) -> InterviewOut:
    plan = await repo.get_plan(db, session.id)
    questions = await repo.get_questions(db, session.id)
    configuration = session.configuration
    in_progress = session.status == SessionStatus.IN_PROGRESS
    open_turn = await runner.waiting_turn(session.id) if in_progress else None
    if runner.is_busy(session.id):
        open_turn = None
    return InterviewOut(
        id=session.id,
        status=SessionStatus(session.status),
        candidate_name=configuration.profile.name,
        target_role=configuration.profile.target_role,
        interview_type=InterviewType(configuration.interview_type),
        interview_type_label=INTERVIEW_TYPE_LABELS[InterviewType(configuration.interview_type)],
        difficulty=DifficultyMode(configuration.difficulty),
        duration_minutes=configuration.duration_minutes,
        created_at=session.created_at,
        started_at=session.started_at,
        completed_at=session.completed_at,
        end_reason=session.end_reason,
        demo=session.inference_mode == "mock",
        error=session.error,
        stages=[
            StageOut(**{key: stage[key] for key in StageOut.model_fields})
            for stage in (plan.plan["stages"] if plan else [])
        ],
        current_stage=session.stage,
        remaining_seconds=int(clock.remaining_seconds(session)),
        thinking=in_progress and open_turn is None,
        open_turn=open_turn,
        turns=[
            TurnOut(
                turn_index=q.turn_index,
                text=q.text,
                stage=q.topic,
                answer=q.response.text if q.response else None,
                skipped=bool(q.response and q.response.skipped),
            )
            for q in questions
        ],
        pending_transcript=_pending_transcript(questions, open_turn),
        has_audio=any(q.transcript and q.transcript.audio_path for q in questions),
    )


def _pending_transcript(
    questions: Sequence[InterviewQuestion], open_turn: int | None
) -> PendingTranscript | None:
    """A transcript the candidate has not submitted yet, for example after a page reload."""
    for question in questions:
        if question.turn_index == open_turn and question.transcript and question.transcript.raw_text:
            return PendingTranscript(
                text=question.transcript.raw_text,
                confidence=question.transcript.confidence,
                low_confidence=question.transcript.low_confidence,
            )
    return None


async def transcription_keyterms(db: AsyncSession, session: InterviewSession) -> list[str]:
    """Terms the speech service should expect: subjects, topics and resume skills."""
    plan = await repo.get_plan(db, session.id)
    terms = list(session.configuration.subjects)
    if plan:
        for stage in plan.plan["stages"]:
            if stage["kind"] == "assessment":
                terms.append(stage["name"])
        terms += (plan.document_analysis or {}).get("skills", [])
    unique = {term.lower(): term for term in terms if 1 < len(term) <= 40}
    return list(unique.values())[:MAX_KEYTERMS]


def estimate_quota(llm: LLMService, settings: Settings, duration_minutes: int) -> QuotaOut:
    """Whether today's remaining free quota is likely to cover an interview of this length."""
    topics = assessment_stage_count(duration_minutes)
    by_plan = topics * (1 + settings.max_followups_per_topic)
    questions = min(by_plan, max(2, duration_minutes // 2))
    # Two calls per scored answer (evaluate, plan), plus documents, plan and report.
    calls = questions * 2 + 3
    tokens = questions * 5_500 + 14_000
    primary = llm.quota()[0]
    requests_left, tokens_left = primary.requests_left_today, primary.tokens_left_today
    enough = (requests_left is None or requests_left >= calls) and (
        tokens_left is None or tokens_left >= tokens
    )
    return QuotaOut(
        requests_left_today=requests_left,
        tokens_left_today=tokens_left,
        enough=enough,
        estimated_requests=calls,
    )
