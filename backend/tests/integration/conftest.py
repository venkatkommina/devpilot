import asyncio
import os
import uuid
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from pathlib import Path

import httpx
import pytest
import respx
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from sqlalchemy import make_url, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from devpilot.api.app import create_app
from devpilot.db.engine import create_engine
from devpilot.db.session import create_session_factory
from devpilot.services.ingestion import IngestionService
from tests.archives import member, tarball
from tests.conftest import client_for, make_settings

ADMIN_URL = os.environ.get(
    "TEST_DATABASE_URL",
    "postgresql+asyncpg://devpilot:devpilot@127.0.0.1:5433/devpilot",
)
ALEMBIC_INI = Path(__file__).parents[2] / "alembic.ini"
SHA = "a" * 40
OTHER_SHA = "b" * 40


async def run_admin_sql(statement: str, **params: object) -> None:
    # CREATE DATABASE can't run inside a transaction
    engine = create_async_engine(ADMIN_URL, isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as connection:
            await connection.execute(text(statement), params)
    finally:
        await engine.dispose()


async def fetch_values(url: str, statement: str) -> list[object]:
    engine = create_async_engine(url)
    try:
        async with engine.connect() as connection:
            return list((await connection.execute(text(statement))).scalars())
    finally:
        await engine.dispose()


def alembic_config(url: str) -> Config:
    config = Config(str(ALEMBIC_INI))
    config.attributes["database_url"] = url
    return config


@pytest.fixture
def database_url() -> Iterator[str]:
    name = f"devpilot_test_{uuid.uuid4().hex[:12]}"
    asyncio.run(run_admin_sql(f'CREATE DATABASE "{name}"'))
    try:
        yield make_url(ADMIN_URL).set(database=name).render_as_string(hide_password=False)
    finally:
        asyncio.run(run_admin_sql(f'DROP DATABASE "{name}" WITH (FORCE)'))


@pytest.fixture
def migrated_url(database_url: str) -> str:
    command.upgrade(alembic_config(database_url), "head")
    return database_url


@pytest.fixture
async def sessions(migrated_url: str) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_engine(make_settings(migrated_url))
    yield create_session_factory(engine)
    await engine.dispose()


@dataclass
class Api:
    client: httpx.AsyncClient
    app: FastAPI

    async def connect(self, **body: str) -> httpx.Response:
        body = {"url": "https://github.com/Octo/Demo", **body}
        return await self.client.post("/api/v1/repositories", json=body)

    async def wait_for_ingestion(self) -> None:
        ingestion: IngestionService = self.app.state.ingestion
        await ingestion.wait_until_idle()


@pytest.fixture
async def api(migrated_url: str) -> AsyncIterator[Api]:
    app = create_app(make_settings(migrated_url))
    async with client_for(app) as client:
        yield Api(client, app)


def default_archive() -> bytes:
    return tarball(
        member("README.md", b"# Demo\n"),
        member("src/auth.py", b"def verify_token(token):\n    return token\n"),
        member("logo.png", b"\x89PNG\x00\x00"),
        member("link", type_=b"2", link="/etc/passwd"),
    )


class FakeGitHub:
    def __init__(self, router: respx.MockRouter) -> None:
        # GitHub treats owner and name case-insensitively
        repo = r"(?i)^https://api\.github\.com/repos/octo/demo"
        self.repository = router.get(url__regex=repo + "$")
        self.repository.respond(
            json={
                "owner": {"login": "Octo"},
                "name": "Demo",
                "default_branch": "main",
                "description": "A demo",
                "html_url": "https://github.com/Octo/Demo",
                "private": False,
            }
        )
        self.commit = router.get(url__regex=repo + "/commits/")
        self.commit.respond(text=SHA)
        self.tarball = router.get(url__regex=repo + "/tarball/")
        self.tarball.respond(content=default_archive())


@pytest.fixture
def github() -> Iterator[FakeGitHub]:
    with respx.mock(assert_all_called=False) as router:
        yield FakeGitHub(router)
