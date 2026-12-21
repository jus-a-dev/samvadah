"""Uploads that feed an interview: resumes and job descriptions."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, UploadFile

from app.api.deps import ContainerDep, DbDep, UserDep
from app.db.models import JobDescription, Resume
from app.graph.nodes import JOB_DESCRIPTION_CHARACTERS, RESUME_CHARACTERS
from app.schemas.api import JobDescriptionIn, JobDescriptionOut, ResumeOut
from app.services.resume import ResumeError, parse_resume

router = APIRouter(tags=["inputs"])


@router.post("/resumes", status_code=201)
async def upload_resume(file: UploadFile, user_id: UserDep, db: DbDep, container: ContainerDep) -> ResumeOut:
    """Read a PDF resume. Only its text is stored; the file itself is discarded."""
    # One byte past the limit is enough to know the file is too large.
    data = await file.read(container.settings.resume_max_bytes + 1)
    try:
        parsed = await parse_resume(file.filename or "resume.pdf", data, container.settings)
    except ResumeError as error:
        raise HTTPException(422, str(error)) from error
    resume = Resume(
        user_id=user_id,
        filename=parsed.filename,
        sha256=parsed.sha256,
        page_count=parsed.page_count,
        text=parsed.text,
    )
    db.add(resume)
    await db.commit()
    return ResumeOut(
        id=resume.id,
        filename=resume.filename,
        page_count=resume.page_count,
        characters=len(resume.text),
        truncated=len(resume.text) > RESUME_CHARACTERS,
    )


@router.post("/job-descriptions", status_code=201)
async def save_job_description(body: JobDescriptionIn, user_id: UserDep, db: DbDep) -> JobDescriptionOut:
    job = JobDescription(user_id=user_id, text=body.text.replace("\x00", ""))
    db.add(job)
    await db.commit()
    return JobDescriptionOut(
        id=job.id, characters=len(job.text), truncated=len(job.text) > JOB_DESCRIPTION_CHARACTERS
    )
