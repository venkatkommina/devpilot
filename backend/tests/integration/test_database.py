import asyncio
import os
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import make_url, text
from sqlalchemy.ext.asyncio import create_async_engine

from devpilot.api.app import create_app
from devpilot.db.engine import create_engine
from devpilot.db.models import Base
from devpilot.db.session import create_session_factory
from tests.conftest import client_for, make_settings

ADMIN_URL = os.environ.get(
    "TEST_DATABASE_URL",
    "postgresql+asyncpg://devpilot:devpilot@127.0.0.1:5433/devpilot",
)
ALEMBIC_INI = Path(__file__).parents[2] / "alembic.ini"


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


@pytest.fixture
def database_url() -> Iterator[str]:
    name = f"devpilot_test_{uuid.uuid4().hex[:12]}"
    asyncio.run(run_admin_sql(f'CREATE DATABASE "{name}"'))
    try:
        yield make_url(ADMIN_URL).set(database=name).render_as_string(hide_password=False)
    finally:
        asyncio.run(run_admin_sql(f'DROP DATABASE "{name}" WITH (FORCE)'))


def alembic_config(url: str) -> Config:
    config = Config(str(ALEMBIC_INI))
    config.attributes["database_url"] = url
    return config


def installed_extensions(url: str) -> list[object]:
    return asyncio.run(fetch_values(url, "SELECT extname FROM pg_extension"))


def test_migrations_upgrade_and_downgrade(database_url: str) -> None:
    config = alembic_config(database_url)
    assert "pg_trgm" not in installed_extensions(database_url)

    command.upgrade(config, "head")
    assert "pg_trgm" in installed_extensions(database_url)
    assert asyncio.run(fetch_values(database_url, "SELECT version_num FROM alembic_version")) == [
        "0002"
    ]

    command.downgrade(config, "base")
    assert "pg_trgm" not in installed_extensions(database_url)

    command.upgrade(config, "head")
    assert "pg_trgm" in installed_extensions(database_url)


def public_tables(url: str) -> set[object]:
    return set(
        asyncio.run(
            fetch_values(url, "SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
        )
    )


def test_migrations_create_and_drop_every_table(database_url: str) -> None:
    config = alembic_config(database_url)

    command.upgrade(config, "head")
    assert public_tables(database_url) == {"alembic_version", *Base.metadata.tables}

    command.downgrade(config, "base")
    assert public_tables(database_url) == {"alembic_version"}


def test_models_match_the_migrations(database_url: str) -> None:
    command.upgrade(alembic_config(database_url), "head")

    async def diff() -> list[object]:
        engine = create_async_engine(database_url)
        try:
            async with engine.connect() as connection:
                return await connection.run_sync(
                    lambda sync: compare_metadata(MigrationContext.configure(sync), Base.metadata)
                )
        finally:
            await engine.dispose()

    assert asyncio.run(diff()) == []


async def test_session_runs_queries(database_url: str) -> None:
    engine = create_engine(make_settings(database_url))
    try:
        async with create_session_factory(engine)() as session:
            assert (await session.execute(text("SELECT 1"))).scalar_one() == 1
    finally:
        await engine.dispose()


async def test_ready_returns_200_with_a_database(database_url: str) -> None:
    async with client_for(create_app(make_settings(database_url))) as client:
        response = await client.get("/api/v1/ready")

    assert response.status_code == 200
    assert response.json() == {"status": "ready", "checks": {"database": "ok"}}


async def test_ready_returns_503_after_the_database_is_dropped(database_url: str) -> None:
    name = make_url(database_url).database
    async with client_for(create_app(make_settings(database_url))) as client:
        assert (await client.get("/api/v1/ready")).status_code == 200
        await run_admin_sql(f'ALTER DATABASE "{name}" WITH ALLOW_CONNECTIONS false')
        await run_admin_sql(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = :name",
            name=name,
        )

        response = await client.get("/api/v1/ready")

    assert response.status_code == 503
