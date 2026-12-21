"""Shared request dependencies: the container, a database session and the anonymous user."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, HTTPException, Path, Request, Response
from fastapi.requests import HTTPConnection
from itsdangerous import BadSignature, URLSafeTimedSerializer
from sqlalchemy import func, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.container import Container
from app.db import repository as repo
from app.db.models import InterviewSession, User

COOKIE_NAME = "samvadah_user"
COOKIE_SECONDS = 180 * 24 * 3600


def get_container(connection: HTTPConnection) -> Container:
    container = connection.app.state.container
    assert isinstance(container, Container)
    return container


ContainerDep = Annotated[Container, Depends(get_container)]


async def get_db(container: ContainerDep) -> AsyncIterator[AsyncSession]:
    async with container.sessions() as db:
        yield db


DbDep = Annotated[AsyncSession, Depends(get_db)]


def _serializer(settings: Settings) -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(settings.secret_key.get_secret_value(), salt="anonymous-user")


def read_user_id(connection: HTTPConnection, settings: Settings) -> uuid.UUID | None:
    """The user named by the cookie, if its signature is valid."""
    value = connection.cookies.get(COOKIE_NAME)
    if not value:
        return None
    try:
        return uuid.UUID(_serializer(settings).loads(value, max_age=COOKIE_SECONDS))
    except (BadSignature, ValueError, TypeError, AttributeError):
        return None


async def get_user_id(request: Request, response: Response, db: DbDep, container: ContainerDep) -> uuid.UUID:
    """Return the browser's user, creating one on the first visit."""
    settings = container.settings
    user_id = read_user_id(request, settings)
    if user_id is not None:
        found = await db.execute(update(User).where(User.id == user_id).values(last_seen_at=func.now()))
        await db.commit()
        if not found.rowcount:  # type: ignore[attr-defined]
            user_id = None
    if user_id is None:
        user = User()
        db.add(user)
        await db.commit()
        user_id = user.id
        response.set_cookie(
            COOKIE_NAME,
            _serializer(settings).dumps(str(user_id)),
            max_age=COOKIE_SECONDS,
            httponly=True,
            samesite="lax",
            secure=settings.cookie_secure,
            path="/",
        )
    return user_id


UserDep = Annotated[uuid.UUID, Depends(get_user_id)]


async def get_interview(
    db: DbDep, user_id: UserDep, interview_id: Annotated[uuid.UUID, Path()]
) -> InterviewSession:
    """Another user's interview looks exactly like one that does not exist."""
    session = await repo.get_session(db, interview_id, user_id=user_id)
    if session is None:
        raise HTTPException(404, "Interview not found")
    return session


InterviewDep = Annotated[InterviewSession, Depends(get_interview)]
