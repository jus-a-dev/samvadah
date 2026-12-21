"""Database access. Writes made by graph nodes are upserts, so a node can safely run twice."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db.models import (
    AnswerEvaluation,
    CandidateProfile,
    CandidateResponse,
    InterviewConfiguration,
    InterviewPlan,
    InterviewQuestion,
    InterviewReport,
    InterviewSession,
    JobDescription,
    Resume,
    Transcript,
)


async def get_session(
    db: AsyncSession, session_id: uuid.UUID, *, user_id: uuid.UUID | None = None, lock: bool = False
) -> InterviewSession | None:
    """Load a session. Passing `user_id` hides sessions that belong to someone else."""
    query = select(InterviewSession).where(InterviewSession.id == session_id)
    if user_id is not None:
        query = query.where(InterviewSession.user_id == user_id)
    if lock:
        query = query.with_for_update(of=InterviewSession)
    return (await db.execute(query)).unique().scalar_one_or_none()


async def list_sessions(
    db: AsyncSession, user_id: uuid.UUID
) -> list[tuple[InterviewSession, float | None, int]]:
    """Sessions with their overall score and number of questions, newest first."""
    counts = (
        select(InterviewQuestion.session_id, func.count().label("questions"))
        .group_by(InterviewQuestion.session_id)
        .subquery()
    )
    rows = await db.execute(
        select(InterviewSession, InterviewReport.overall_score, func.coalesce(counts.c.questions, 0))
        .outerjoin(InterviewReport, InterviewReport.session_id == InterviewSession.id)
        .outerjoin(counts, counts.c.session_id == InterviewSession.id)
        .where(InterviewSession.user_id == user_id)
        .order_by(InterviewSession.created_at.desc())
    )
    return [(session, score, questions) for session, score, questions in rows.unique()]


async def get_plan(db: AsyncSession, session_id: uuid.UUID) -> InterviewPlan | None:
    return await db.scalar(select(InterviewPlan).where(InterviewPlan.session_id == session_id))


async def get_report(db: AsyncSession, session_id: uuid.UUID) -> InterviewReport | None:
    return await db.scalar(select(InterviewReport).where(InterviewReport.session_id == session_id))


async def get_questions(db: AsyncSession, session_id: uuid.UUID) -> Sequence[InterviewQuestion]:
    query = (
        select(InterviewQuestion)
        .where(InterviewQuestion.session_id == session_id)
        .order_by(InterviewQuestion.turn_index)
        .options(
            selectinload(InterviewQuestion.response).selectinload(CandidateResponse.evaluation),
            selectinload(InterviewQuestion.transcript),
        )
        .execution_options(populate_existing=True)
    )
    return (await db.execute(query)).scalars().all()


async def get_question(db: AsyncSession, session_id: uuid.UUID, turn_index: int) -> InterviewQuestion | None:
    return await db.scalar(
        select(InterviewQuestion).where(
            InterviewQuestion.session_id == session_id, InterviewQuestion.turn_index == turn_index
        )
    )


async def _upsert(db: AsyncSession, model: type[Any], keys: dict[str, Any], values: dict[str, Any]) -> None:
    statement = insert(model).values(id=uuid.uuid4(), **keys, **values)
    await db.execute(statement.on_conflict_do_update(index_elements=list(keys), set_=values))


async def save_plan(db: AsyncSession, session_id: uuid.UUID, **values: Any) -> None:
    await _upsert(db, InterviewPlan, {"session_id": session_id}, values)


async def save_question(db: AsyncSession, session_id: uuid.UUID, turn_index: int, **values: Any) -> None:
    await _upsert(db, InterviewQuestion, {"session_id": session_id, "turn_index": turn_index}, values)


async def save_transcript(db: AsyncSession, question_id: uuid.UUID, **values: Any) -> None:
    await _upsert(db, Transcript, {"question_id": question_id}, values)


async def save_response(db: AsyncSession, question_id: uuid.UUID, **values: Any) -> None:
    await _upsert(db, CandidateResponse, {"question_id": question_id}, values)


async def save_evaluation(db: AsyncSession, response_id: uuid.UUID, **values: Any) -> None:
    await _upsert(db, AnswerEvaluation, {"response_id": response_id}, values)


async def save_report(db: AsyncSession, session_id: uuid.UUID, **values: Any) -> None:
    await _upsert(db, InterviewReport, {"session_id": session_id}, values)


async def audio_paths(db: AsyncSession, session_id: uuid.UUID) -> list[str]:
    rows = await db.scalars(
        select(Transcript.audio_path).where(
            Transcript.session_id == session_id, Transcript.audio_path.is_not(None)
        )
    )
    return [path for path in rows if path]


async def delete_session(db: AsyncSession, session: InterviewSession) -> None:
    """Remove a session and the inputs that only it used."""
    configuration = session.configuration
    await db.execute(delete(InterviewSession).where(InterviewSession.id == session.id))
    await db.execute(delete(InterviewConfiguration).where(InterviewConfiguration.id == configuration.id))
    for model, key in (
        (CandidateProfile, configuration.profile_id),
        (Resume, configuration.resume_id),
        (JobDescription, configuration.job_description_id),
    ):
        if key is None:
            continue
        column = {
            CandidateProfile: InterviewConfiguration.profile_id,
            Resume: InterviewConfiguration.resume_id,
            JobDescription: InterviewConfiguration.job_description_id,
        }[model]
        still_used = await db.scalar(select(func.count()).where(column == key))
        if not still_used:
            await db.execute(delete(model).where(model.id == key))
