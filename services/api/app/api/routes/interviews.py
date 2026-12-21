"""Interview lifecycle, history, reports and deletion."""

from __future__ import annotations

import re
import uuid

import anyio.to_thread
from fastapi import APIRouter, HTTPException, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import ContainerDep, DbDep, InterviewDep, UserDep
from app.container import Container
from app.db import repository as repo
from app.graph.nodes import clip_key
from app.graph.runner import InterviewStateError, public_message
from app.providers.errors import ProviderError
from app.reports.pdf import render_pdf
from app.schemas.api import InterviewCreate, InterviewOut, InterviewSummary, ResponseIn, StartIn
from app.schemas.enums import INTERVIEW_TYPE_LABELS, InterviewType, SessionStatus
from app.schemas.report import InterviewReportData
from app.services import clock
from app.services.interview_service import NotFoundError, create_interview, describe_interview

router = APIRouter(prefix="/interviews", tags=["interviews"])


async def _describe(db: AsyncSession, container: Container, interview_id: uuid.UUID) -> InterviewOut:
    db.expire_all()
    session = await repo.get_session(db, interview_id)
    if session is None:
        raise HTTPException(404, "Interview not found")
    return await describe_interview(db, session, container.runner)


@router.post("", status_code=201)
async def create(body: InterviewCreate, user_id: UserDep, db: DbDep, container: ContainerDep) -> InterviewOut:
    try:
        session = await create_interview(db, user_id, body, container.settings)
    except NotFoundError as error:
        raise HTTPException(404, str(error)) from error
    return await describe_interview(db, session, container.runner)


@router.get("")
async def history(user_id: UserDep, db: DbDep) -> list[InterviewSummary]:
    return [
        InterviewSummary(
            id=session.id,
            status=SessionStatus(session.status),
            target_role=session.configuration.profile.target_role,
            interview_type_label=INTERVIEW_TYPE_LABELS[InterviewType(session.configuration.interview_type)],
            duration_minutes=session.configuration.duration_minutes,
            created_at=session.created_at,
            questions=questions,
            overall_score=score,
            demo=session.inference_mode == "mock",
        )
        for session, score, questions in await repo.list_sessions(db, user_id)
    ]


@router.get("/{interview_id}")
async def read(interview: InterviewDep, db: DbDep, container: ContainerDep) -> InterviewOut:
    return await describe_interview(db, interview, container.runner)


@router.post("/{interview_id}/plan")
async def generate_plan(interview: InterviewDep, db: DbDep, container: ContainerDep) -> InterviewOut:
    """Generate the interview plan. Returns the existing plan if there already is one."""
    if interview.status in (SessionStatus.CREATED, SessionStatus.PLANNING):
        if missing := container.settings.missing_keys():
            raise HTTPException(503, f"The server is missing these settings: {', '.join(missing)}")
        interview.status = SessionStatus.PLANNING
        interview.error = None
        await db.commit()
        try:
            await container.runner.prepare(interview.id)
        except ProviderError as error:
            raise HTTPException(503, public_message(error)) from error
    return await _describe(db, container, interview.id)


@router.post("/{interview_id}/start")
async def start(body: StartIn, interview: InterviewDep, db: DbDep, container: ContainerDep) -> InterviewOut:
    """Begin the interview. Requires consent, because answers are sent to external services."""
    if interview.status == SessionStatus.READY:
        interview.consented_at = clock.now()
        await db.commit()
        await container.runner.start(interview.id)
    elif interview.status != SessionStatus.IN_PROGRESS:
        raise HTTPException(409, "This interview cannot be started")
    return await _describe(db, container, interview.id)


@router.post("/{interview_id}/responses")
async def submit_response(
    body: ResponseIn, interview: InterviewDep, db: DbDep, container: ContainerDep
) -> InterviewOut:
    """Submit a typed answer and wait for the next question."""
    if interview.status != SessionStatus.IN_PROGRESS:
        raise HTTPException(409, "The interview is not in progress")
    if interview.clock_started_at is None:
        clock.start_clock(interview)
        await db.commit()
    try:
        await container.runner.answer(
            interview.id, body.turn_index, text=body.text, source="text", skipped=body.skipped
        )
    except InterviewStateError as error:
        raise HTTPException(409, str(error)) from error
    return await _describe(db, container, interview.id)


@router.post("/{interview_id}/end")
async def end(interview: InterviewDep, db: DbDep, container: ContainerDep) -> InterviewOut:
    if interview.status != SessionStatus.IN_PROGRESS:
        raise HTTPException(409, "The interview is not in progress")
    try:
        await container.runner.finish(interview.id)
    except InterviewStateError as error:
        raise HTTPException(409, str(error)) from error
    return await _describe(db, container, interview.id)


@router.get("/{interview_id}/questions/{turn_index}/audio")
async def question_audio(
    turn_index: int, interview: InterviewDep, db: DbDep, container: ContainerDep
) -> Response:
    """The spoken question. Generated again if it is no longer in memory."""
    question = await repo.get_question(db, interview.id, turn_index)
    if question is None:
        raise HTTPException(404, "Question not found")
    try:
        clip = await container.synthesizer.synthesize(clip_key(interview.id, turn_index), question.text)
    except ProviderError as error:
        raise HTTPException(503, "The interviewer's voice is unavailable right now") from error
    return Response(clip.data, media_type=clip.media_type, headers={"Cache-Control": "private, max-age=3600"})


async def _load_report(db: AsyncSession, interview_id: uuid.UUID) -> InterviewReportData:
    report = await repo.get_report(db, interview_id)
    if report is None:
        raise HTTPException(404, "The report is not ready yet")
    return InterviewReportData.model_validate(report.data)


@router.get("/{interview_id}/report")
async def report(interview: InterviewDep, db: DbDep) -> InterviewReportData:
    return await _load_report(db, interview.id)


@router.post("/{interview_id}/report")
async def rebuild_report(interview: InterviewDep, db: DbDep, container: ContainerDep) -> InterviewReportData:
    """Try again to write the summary if it was unavailable when the interview ended."""
    current = await _load_report(db, interview.id)
    if current.narrative_available:
        return current
    return await container.reports.build(interview.id)


@router.get("/{interview_id}/report.pdf")
async def report_pdf(interview: InterviewDep, db: DbDep) -> Response:
    data = await _load_report(db, interview.id)
    pdf = await anyio.to_thread.run_sync(render_pdf, data)
    slug = re.sub(r"[^a-z0-9]+", "-", data.candidate_name.lower()).strip("-") or "candidate"
    name = f"interview-report-{slug}-{data.interview_date:%Y-%m-%d}.pdf"
    return Response(
        pdf, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{name}"'}
    )


@router.delete("/{interview_id}/audio", status_code=204)
async def delete_audio(interview: InterviewDep, container: ContainerDep) -> None:
    await container.retention.delete_audio(interview.id)


@router.delete("/{interview_id}", status_code=204)
async def delete_interview(interview: InterviewDep, container: ContainerDep) -> None:
    if container.runner.is_busy(interview.id):
        raise HTTPException(409, "The interviewer is still working. Try again in a moment.")
    await container.retention.delete_interview(interview)
