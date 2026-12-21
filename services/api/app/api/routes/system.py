"""Health, public configuration and remaining quota."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query
from sqlalchemy import text

from app.api.deps import ContainerDep, DbDep
from app.schemas.api import AppConfigOut, QuotaOut
from app.services.interview_service import estimate_quota

router = APIRouter(tags=["system"])


@router.get("/health")
async def health(db: DbDep) -> dict[str, str]:
    await db.execute(text("select 1"))
    return {"status": "ok"}


@router.get("/config")
async def config(container: ContainerDep) -> AppConfigOut:
    """What the browser needs to know. Names of missing settings only, never values."""
    settings = container.settings
    services = []
    if not settings.is_mock:
        services.append("Groq" if "groq.com" in settings.llm_base_url else "the configured language model")
        if "deepgram" in (settings.stt_provider, settings.tts_provider):
            services.append("Deepgram")
    return AppConfigOut(
        demo=settings.is_mock,
        missing_keys=settings.missing_keys(),
        voice_input=container.voice_input,
        voice_output=container.voice_output,
        resume_max_bytes=settings.resume_max_bytes,
        resume_max_pages=settings.resume_max_pages,
        audio_retention_hours=settings.audio_retention_hours,
        interview_retention_days=settings.interview_retention_days,
        services=services,
    )


@router.get("/quota")
async def quota(
    container: ContainerDep, duration_minutes: Annotated[int, Query(ge=5, le=60)] = 30
) -> QuotaOut:
    return estimate_quota(container.llm, container.settings, duration_minutes)
