"""Shared fixtures. Tests use mock inference and a real Postgres database."""

from __future__ import annotations

import asyncio
import os
import socket
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn
from alembic.config import Config
from fastapi import FastAPI
from sqlalchemy import create_engine, text

from alembic import command
from app.config import Settings
from app.container import Container
from app.db.models import Base
from app.main import create_app

API_ROOT = Path(__file__).resolve().parents[1]
TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "postgresql://localhost:5432/samvadah_test")
ORIGIN = "http://localhost:3000"


def make_settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "environment": "test",
        "inference_mode": "mock",
        "database_url": TEST_DATABASE_URL,
        "secret_key": "test-secret-key-test-secret-key-1234",
        "log_level": "WARNING",
        **overrides,
    }
    return Settings(_env_file=None, **values)


@pytest.fixture(scope="session")
def database() -> None:
    if not TEST_DATABASE_URL.rsplit("/", 1)[1].endswith("_test"):
        pytest.exit("TEST_DATABASE_URL must point at a database whose name ends in _test")
    url = make_settings().sqlalchemy_url
    config = Config(str(API_ROOT / "alembic.ini"))
    config.cmd_opts = type("Options", (), {"x": [f"url={url}"]})()
    command.upgrade(config, "head")


@pytest.fixture
def clean_database(database: None) -> None:
    engine = create_engine(make_settings().sqlalchemy_url)
    tables = ", ".join(table.name for table in Base.metadata.sorted_tables)
    with engine.begin() as connection:
        connection.execute(text(f"truncate {tables} cascade"))
    engine.dispose()


@asynccontextmanager
async def serve(app: FastAPI) -> AsyncIterator[str]:
    """Run an app on a free port, so tests use real HTTP and WebSocket connections."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    task = asyncio.create_task(server.serve())
    while not server.started:
        if task.done():
            await task
        await asyncio.sleep(0.01)
    try:
        yield f"127.0.0.1:{port}"
    finally:
        server.should_exit = True
        await task


class Api:
    """A browser: one cookie jar talking to one server."""

    def __init__(self, host: str, app: FastAPI) -> None:
        self.host = host
        self.app = app
        self.http = httpx.AsyncClient(
            base_url=f"http://{host}/api", headers={"Origin": ORIGIN}, timeout=30, trust_env=False
        )

    @property
    def container(self) -> Container:
        return self.app.state.container

    @property
    def cookie_header(self) -> str:
        return "; ".join(f"{name}={value}" for name, value in self.http.cookies.items())

    async def create(self, **overrides: Any) -> dict[str, Any]:
        body = {
            "candidate_name": "Asha Rao",
            "target_role": "Machine Learning Engineer",
            "experience_level": "entry",
            "interview_type": "machine_learning",
            "subjects": ["Model evaluation", "Feature engineering"],
            "duration_minutes": 10,
            "difficulty": "adaptive",
            **overrides,
        }
        response = await self.http.post("/interviews", json=body)
        assert response.status_code == 201, response.text
        return response.json()

    async def begin(self, **overrides: Any) -> dict[str, Any]:
        """Create, plan and start an interview."""
        interview = await self.create(**overrides)
        planned = await self.http.post(f"/interviews/{interview['id']}/plan")
        assert planned.status_code == 200, planned.text
        started = await self.http.post(f"/interviews/{interview['id']}/start", json={"consent": True})
        assert started.status_code == 200, started.text
        return started.json()

    async def answer(self, interview: dict[str, Any], text: str) -> dict[str, Any]:
        response = await self.http.post(
            f"/interviews/{interview['id']}/responses",
            json={"turn_index": interview["open_turn"], "text": text},
        )
        assert response.status_code == 200, response.text
        return response.json()

    async def finish(self, interview: dict[str, Any], text: str, limit: int = 30) -> dict[str, Any]:
        """Give the same answer until the interview completes."""
        for _ in range(limit):
            if interview["status"] == "completed":
                return interview
            interview = await self.answer(interview, text)
        raise AssertionError("The interview did not finish")


ApiFactory = Callable[..., Awaitable[Api]]


@pytest.fixture
async def make_api(clean_database: None) -> AsyncIterator[ApiFactory]:
    """Start servers with custom settings. Each call returns a browser with its own cookies."""
    async with contextmanager_stack() as enter:

        async def factory(**overrides: Any) -> Api:
            app = create_app(make_settings(**overrides))
            host = await enter(serve(app))
            return Api(host, app)

        yield factory


@asynccontextmanager
async def contextmanager_stack() -> AsyncIterator[Callable[[Any], Awaitable[Any]]]:
    from contextlib import AsyncExitStack

    async with AsyncExitStack() as stack:
        yield stack.enter_async_context


@pytest.fixture
async def api(make_api: ApiFactory) -> Api:
    return await make_api()


STRONG = (
    "I would compare precision and recall because the costs differ, for example in fraud detection a missed "
    "case costs more, so the trade-off depends on the threshold we choose."
)
WEAK = "I think it is just accuracy maybe"
