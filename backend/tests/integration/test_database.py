import asyncio
from datetime import UTC, datetime

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import make_url, text
from sqlalchemy.ext.asyncio import create_async_engine

from devpilot.api.app import create_app
from devpilot.db.engine import create_engine
from devpilot.db.models import Base
from devpilot.db.session import create_session_factory
from tests.conftest import client_for, make_settings
from tests.integration.conftest import alembic_config, fetch_values, run_admin_sql


def installed_extensions(url: str) -> list[object]:
    return asyncio.run(fetch_values(url, "SELECT extname FROM pg_extension"))


def test_migrations_upgrade_and_downgrade(database_url: str) -> None:
    config = alembic_config(database_url)
    assert "pg_trgm" not in installed_extensions(database_url)

    command.upgrade(config, "head")
    assert "pg_trgm" in installed_extensions(database_url)
    assert asyncio.run(fetch_values(database_url, "SELECT version_num FROM alembic_version")) == [
        "0005"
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


def seed_ownerless_conversation(database_url: str) -> None:
    async def seed() -> None:
        engine = create_async_engine(database_url)
        try:
            async with engine.begin() as connection:
                await connection.execute(
                    text(
                        "WITH r AS (INSERT INTO repositories"
                        " (owner, name, default_branch, html_url)"
                        " VALUES ('o', 'n', 'main', 'u') RETURNING id),"
                        " s AS (INSERT INTO repository_snapshots (repository_id, commit_sha, ref)"
                        " SELECT id, repeat('a', 40), 'main' FROM r RETURNING id, repository_id)"
                        " INSERT INTO conversations (repository_id, snapshot_id)"
                        " SELECT repository_id, id FROM s"
                    )
                )
        finally:
            await engine.dispose()

    asyncio.run(seed())


async def run_sql(database_url: str, statement: str, **values: object) -> None:
    engine = create_async_engine(database_url)
    try:
        async with engine.begin() as connection:
            await connection.execute(text(statement), values)
    finally:
        await engine.dispose()


def test_adding_ownership_keeps_existing_conversations(database_url: str) -> None:
    config = alembic_config(database_url)
    command.upgrade(config, "0002")

    seed_ownerless_conversation(database_url)
    ownerless = "SELECT count(*) FROM conversations WHERE user_id IS NULL"

    command.upgrade(config, "0003")
    assert asyncio.run(fetch_values(database_url, ownerless)) == [1]

    command.downgrade(config, "0002")
    assert asyncio.run(fetch_values(database_url, "SELECT count(*) FROM conversations")) == [1]
    command.upgrade(config, "0003")


OWNERS = (
    "SELECT u.github_id FROM conversations c JOIN users u ON u.id = c.user_id ORDER BY u.github_id"
)


@pytest.mark.parametrize("owner", [101, 0])
def test_old_conversations_go_to_the_owner(database_url: str, owner: int) -> None:
    config = alembic_config(database_url)
    command.upgrade(config, "0002")
    seed_ownerless_conversation(database_url)
    command.upgrade(config, "0003")
    if owner:
        add = "INSERT INTO users (github_id, login) VALUES (:id, 'a')"
        asyncio.run(run_sql(database_url, add, id=owner))
    config.attributes["owner_github_id"] = owner

    command.upgrade(config, "head")

    assert asyncio.run(fetch_values(database_url, OWNERS)) == [owner]
    command.downgrade(config, "0003")
    assert asyncio.run(fetch_values(database_url, OWNERS)) == [owner]


@pytest.mark.parametrize(
    ("owner", "message"), [(None, "Set OWNER_GITHUB_ID"), (999, "never signed in")]
)
def test_old_conversations_without_a_known_owner_stop_the_upgrade(
    database_url: str, owner: int | None, message: str
) -> None:
    config = alembic_config(database_url)
    command.upgrade(config, "0002")
    seed_ownerless_conversation(database_url)
    command.upgrade(config, "0003")
    config.attributes["owner_github_id"] = owner

    with pytest.raises(RuntimeError, match=message):
        command.upgrade(config, "head")

    # nothing changed
    assert asyncio.run(fetch_values(database_url, "SELECT version_num FROM alembic_version")) == [
        "0003"
    ]
    assert asyncio.run(
        fetch_values(database_url, "SELECT count(*) FROM conversations WHERE user_id IS NULL")
    ) == [1]


CONNECTIONS = (
    "SELECT u.github_id, r.name, c.last_connected_at FROM repository_connections c"
    " JOIN users u ON u.id = c.user_id JOIN repositories r ON r.id = c.repository_id"
    " ORDER BY u.github_id, r.name"
)


def test_connections_are_backfilled_from_existing_conversations(database_url: str) -> None:
    config = alembic_config(database_url)
    command.upgrade(config, "0004")
    # the owner (101) and a stand-in user (0) asked several questions about one repository,
    # the owner also about another; the repository "idle" has none
    seed = [
        "INSERT INTO users (github_id, login) VALUES (101, 'owner'), (0, 'local')",
        "INSERT INTO repositories (owner, name, default_branch, html_url)"
        " VALUES ('o', 'busy', 'main', 'u'), ('o', 'quiet', 'main', 'u'),"
        " ('o', 'idle', 'main', 'u')",
        "INSERT INTO repository_snapshots (repository_id, commit_sha, ref)"
        " SELECT id, repeat('a', 40), 'main' FROM repositories",
        "INSERT INTO conversations (repository_id, snapshot_id, user_id, created_at)"
        " SELECT s.repository_id, s.id, u.id, t.at::timestamptz"
        " FROM (VALUES ('busy', 101, '2026-11-01 10:00+00'), ('busy', 101, '2026-12-01 10:00+00'),"
        " ('quiet', 101, '2026-10-01 10:00+00'), ('busy', 0, '2026-09-01 10:00+00'))"
        " AS t(name, github_id, at)"
        " JOIN repositories r ON r.name = t.name"
        " JOIN repository_snapshots s ON s.repository_id = r.id"
        " JOIN users u ON u.github_id = t.github_id",
    ]
    for statement in seed:
        asyncio.run(run_sql(database_url, statement))

    command.upgrade(config, "head")

    # one row per user and repository, stamped with the latest conversation
    assert asyncio.run(fetch_rows(database_url, CONNECTIONS)) == [
        (0, "busy", datetime(2026, 9, 1, 10, tzinfo=UTC)),
        (101, "busy", datetime(2026, 12, 1, 10, tzinfo=UTC)),
        (101, "quiet", datetime(2026, 10, 1, 10, tzinfo=UTC)),
    ]
    command.downgrade(config, "0004")
    command.upgrade(config, "head")
    assert len(asyncio.run(fetch_rows(database_url, CONNECTIONS))) == 3


def test_the_backfill_works_on_an_empty_database(database_url: str) -> None:
    command.upgrade(alembic_config(database_url), "head")

    assert asyncio.run(fetch_rows(database_url, CONNECTIONS)) == []


async def fetch_rows(database_url: str, statement: str) -> list[tuple[object, ...]]:
    engine = create_async_engine(database_url)
    try:
        async with engine.connect() as connection:
            return [tuple(row) for row in await connection.execute(text(statement))]
    finally:
        await engine.dispose()
