"""Builds and closes everything the application shares between requests."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg import AsyncConnection
from psycopg.rows import DictRow, dict_row
from psycopg_pool import AsyncConnectionPool
from sqlalchemy import update

from app.config import Settings
from app.db.models import InterviewSession
from app.db.session import SessionFactory, create_engine, create_session_factory
from app.graph.nodes import Dependencies, InterviewNodes
from app.graph.runner import InterviewRunner
from app.prompts.library import PromptLibrary
from app.providers.factory import build_limiter, build_llm, build_stt, build_tts
from app.services.events import EventBus
from app.services.llm_service import LLMService
from app.services.report_service import ReportService
from app.services.retention import RetentionService
from app.services.speech import SpeechRecognizer, SpeechSynthesizer

logger = logging.getLogger(__name__)


@dataclass
class Container:
    settings: Settings
    sessions: SessionFactory
    llm: LLMService
    synthesizer: SpeechSynthesizer
    recognizer: SpeechRecognizer
    events: EventBus
    runner: InterviewRunner
    reports: ReportService
    retention: RetentionService
    voice_input: bool
    voice_output: bool


@asynccontextmanager
async def create_container(settings: Settings) -> AsyncIterator[Container]:
    engine = create_engine(settings)
    sessions = create_session_factory(engine)
    pool: AsyncConnectionPool[AsyncConnection[DictRow]] = AsyncConnectionPool(
        settings.psycopg_url,
        min_size=1,
        max_size=10,
        open=False,
        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
    )
    await pool.open(wait=True, timeout=15)
    checkpointer = AsyncPostgresSaver(pool)
    await checkpointer.setup()

    stt, tts = build_stt(settings), build_tts(settings)
    llm = LLMService(build_llm(settings), build_limiter(settings), sessions, settings)
    synthesizer, recognizer = SpeechSynthesizer(tts), SpeechRecognizer(stt)
    prompts, events = PromptLibrary(settings.prompt_version), EventBus()
    reports = ReportService(sessions, llm, prompts, settings)
    nodes = InterviewNodes(
        Dependencies(
            settings=settings,
            sessions=sessions,
            llm=llm,
            speech=synthesizer,
            prompts=prompts,
            events=events,
            reports=reports,
        )
    )
    runner = InterviewRunner(nodes, checkpointer, sessions, events)
    retention = RetentionService(sessions, runner, settings)

    if not settings.is_mock:
        await llm.load_usage()
    async with sessions() as db:
        # Nobody was connected while the server was down, so that time does not count.
        await db.execute(update(InterviewSession).values(clock_started_at=None))
        await db.commit()
    if missing := settings.missing_keys():
        logger.warning(
            "Live mode is missing %s; interviews cannot run until they are set", ", ".join(missing)
        )

    sweeper = asyncio.create_task(retention.run_forever())
    try:
        yield Container(
            settings=settings,
            sessions=sessions,
            llm=llm,
            synthesizer=synthesizer,
            recognizer=recognizer,
            events=events,
            runner=runner,
            reports=reports,
            retention=retention,
            voice_input=bool(stt),
            voice_output=bool(tts),
        )
    finally:
        sweeper.cancel()
        with suppress(asyncio.CancelledError):
            await sweeper
        await runner.shutdown()
        await asyncio.gather(llm.close(), synthesizer.close(), recognizer.close())
        await pool.close()
        await engine.dispose()
