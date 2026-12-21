"""Runs the graph for one session at a time and recovers runs that were cut off."""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections import defaultdict
from collections.abc import Coroutine
from typing import Any

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.types import Command

from app.db import repository as repo
from app.db.models import InterviewSession
from app.db.session import SessionFactory
from app.graph.builder import build_graph
from app.graph.nodes import InterviewNodes
from app.graph.state import InterviewState, SubmittedAnswer
from app.providers.errors import ProviderError, QuotaExceededError
from app.schemas.enums import SessionStatus
from app.services import clock
from app.services.events import EventBus

logger = logging.getLogger(__name__)

# Internal event: the graph has stopped and the interview state can be read.
SETTLED = "settled"


class InterviewStateError(Exception):
    """The request does not fit the interview's current step."""


class InterviewRunner:
    def __init__(
        self,
        nodes: InterviewNodes,
        checkpointer: AsyncPostgresSaver,
        sessions: SessionFactory,
        events: EventBus,
    ) -> None:
        self._graph = build_graph(nodes, checkpointer)
        self._checkpointer = checkpointer
        self._sessions = sessions
        self._events = events
        self._locks: defaultdict[uuid.UUID, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._tasks: set[asyncio.Task[None]] = set()

    # --- Operations -----------------------------------------------------------------------

    async def prepare(self, session_id: uuid.UUID) -> None:
        """Analyse the inputs and generate the plan. Safe to call again after a failure."""
        async with self._locks[session_id]:
            waiting = await self._waiting_for(session_id)
            if waiting is not None:
                return
            snapshot = await self._graph.aget_state(self._config(session_id))
            initial = None if snapshot.next else await self._initial_state(session_id)
            await self._run(session_id, initial)

    async def start(self, session_id: uuid.UUID) -> None:
        """Begin the interview. Calling it again on a running interview does nothing."""
        async with self._locks[session_id]:
            if await self._waiting_for(session_id) != "start":
                return
            async with self._sessions() as db:
                session = await repo.get_session(db, session_id, lock=True)
                assert session is not None
                if session.started_at is None:
                    session.started_at = clock.now()
                session.status = SessionStatus.IN_PROGRESS
                clock.start_clock(session)
                await db.commit()
            self._events.publish(session_id, "interview_started")
            await self._run(session_id, Command(resume=True))

    async def answer(
        self, session_id: uuid.UUID, turn_index: int, *, text: str, source: str, skipped: bool = False
    ) -> None:
        """Submit an answer. Answers to anything but the current question are rejected."""
        if self._locks[session_id].locked():
            raise InterviewStateError("The interviewer is still working on the previous answer")
        async with self._locks[session_id]:
            await self._require_open_question(session_id, turn_index)
            payload: SubmittedAnswer = {
                "text": text.strip(),
                "source": source,
                "skipped": skipped,
                "end_requested": False,
            }
            await self._run(session_id, Command(resume=payload))

    async def finish(self, session_id: uuid.UUID) -> None:
        """End early at the candidate's request, after any step that is still running."""
        async with self._locks[session_id]:
            if await self._waiting_for(session_id) != "answer":
                raise InterviewStateError("The interview is not in progress")
            payload: SubmittedAnswer = {"text": "", "source": "text", "skipped": True, "end_requested": True}
            await self._run(session_id, Command(resume=payload))

    async def recover(self, session_id: uuid.UUID) -> None:
        """Continue a run that stopped mid-step, for example because the server restarted."""
        if self._locks[session_id].locked():
            return
        async with self._locks[session_id]:
            snapshot = await self._graph.aget_state(self._config(session_id))
            interrupted = any(task.interrupts for task in snapshot.tasks)
            if snapshot.next and not interrupted:
                logger.info("Recovering session %s at %s", session_id, snapshot.next)
                await self._run(session_id, None)

    async def forget(self, session_id: uuid.UUID) -> None:
        await self._checkpointer.adelete_thread(str(session_id))
        self._locks.pop(session_id, None)

    def is_busy(self, session_id: uuid.UUID) -> bool:
        return session_id in self._locks and self._locks[session_id].locked()

    async def waiting_turn(self, session_id: uuid.UUID) -> int | None:
        """The turn whose answer is awaited, or None."""
        snapshot = await self._graph.aget_state(self._config(session_id))
        for task in snapshot.tasks:
            for item in task.interrupts:
                if item.value.get("waiting_for") == "answer":
                    return int(item.value["turn_index"])
        return None

    def spawn(self, session_id: uuid.UUID, work: Coroutine[Any, Any, None]) -> None:
        """Run in the background and report failures to connected browsers."""

        async def guarded() -> None:
            try:
                await work
            except InterviewStateError as error:
                self._events.publish(session_id, "error", code="invalid_state", message=str(error))
            except Exception:
                # _run has already logged the failure, stored it and told the browser.
                logger.debug("Background run failed for %s", session_id, exc_info=True)

        task = asyncio.create_task(guarded())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def shutdown(self) -> None:
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)

    # --- Internals ------------------------------------------------------------------------

    async def _run(self, session_id: uuid.UUID, graph_input: Any) -> None:
        try:
            await self._clear_error(session_id)
            await self._graph.ainvoke(graph_input, self._config(session_id))
        except Exception as error:
            message = public_message(error)
            logger.exception("Interview step failed for session %s", session_id)
            async with self._sessions() as db:
                session = await repo.get_session(db, session_id, lock=True)
                if session is not None:
                    session.error = message
                    if session.status == SessionStatus.PLANNING:
                        session.status = SessionStatus.CREATED
                    await db.commit()
            self._events.publish(session_id, "error", code="step_failed", message=message)
            raise
        finally:
            # Listeners react after this coroutine has released the session lock.
            self._events.publish(session_id, SETTLED)

    async def _clear_error(self, session_id: uuid.UUID) -> None:
        """An earlier failure no longer applies once the step is tried again."""
        async with self._sessions() as db:
            session = await repo.get_session(db, session_id, lock=True)
            if session is not None and session.error is not None:
                session.error = None
                await db.commit()

    async def _waiting_for(self, session_id: uuid.UUID) -> str | None:
        snapshot = await self._graph.aget_state(self._config(session_id))
        for task in snapshot.tasks:
            for item in task.interrupts:
                return str(item.value["waiting_for"])
        return None

    async def _require_open_question(self, session_id: uuid.UUID, turn_index: int) -> None:
        current = await self.waiting_turn(session_id)
        if current is None:
            raise InterviewStateError("There is no open question right now")
        if current != turn_index:
            raise InterviewStateError("This question has already been answered")

    async def _initial_state(self, session_id: uuid.UUID) -> InterviewState:
        async with self._sessions() as db:
            session = await repo.get_session(db, session_id)
            assert session is not None
        return initial_state(session)

    @staticmethod
    def _config(session_id: uuid.UUID) -> RunnableConfig:
        return {"configurable": {"thread_id": str(session_id)}, "recursion_limit": 100}


def initial_state(session: InterviewSession) -> InterviewState:
    configuration = session.configuration
    profile = configuration.profile
    return {
        "session_id": str(session.id),
        "profile": {
            "name": profile.name,
            "target_role": profile.target_role,
            "experience_level": profile.experience_level,
        },
        "config": {
            "interview_type": configuration.interview_type,
            "subjects": configuration.subjects,
            "custom_focus": configuration.custom_focus,
            "duration_minutes": configuration.duration_minutes,
            "difficulty": configuration.difficulty,
        },
        "resume_text": configuration.resume.text if configuration.resume else "",
        "job_description": configuration.job_description.text if configuration.job_description else "",
    }


def public_message(error: Exception) -> str:
    """What a candidate may see. Internal details stay in the log."""
    if isinstance(error, QuotaExceededError):
        if error.daily:
            return "Today's free AI quota is used up. Your progress is saved; please continue later."
        return "The AI service is busy. Please try again in a minute."
    if isinstance(error, ProviderError):
        return f"{error}. Please try again."
    return "Something went wrong on our side. Your progress is saved; please try again."
