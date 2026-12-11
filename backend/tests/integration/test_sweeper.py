from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from devpilot.api.app import create_app
from devpilot.db.models import AgentRun, RepositorySnapshot, SnapshotFile
from devpilot.services.sweeper import ORPHANED_MESSAGE
from tests.conftest import client_for, make_settings
from tests.integration.factories import make_conversation, make_file, make_run, make_snapshot

Sessions = async_sessionmaker[AsyncSession]


async def test_startup_fails_orphaned_work_and_leaves_the_rest(
    migrated_url: str, sessions: Sessions
) -> None:
    async with sessions.begin() as session:
        pending = await make_snapshot(session, status="pending")
        ingesting = await make_snapshot(session, status="ingesting")
        ready = await make_snapshot(session, status="ready")
        failed = await make_snapshot(session, status="failed", error="earlier error")
        await make_file(session, ingesting)
        kept_file = await make_file(session, ready)
        queued = await make_run(session, await make_conversation(session, ready), "queued")
        running = await make_run(session, await make_conversation(session, ready), "running")
        done = await make_run(session, await make_conversation(session, ready), "succeeded")

    async with client_for(create_app(make_settings(migrated_url))):
        pass

    async with sessions() as session:
        snapshots = {s.id: s for s in await session.scalars(select(RepositorySnapshot))}
        runs = {r.id: r for r in await session.scalars(select(AgentRun))}
        files = list(await session.scalars(select(SnapshotFile.id)))

    for snapshot in (pending, ingesting):
        assert snapshots[snapshot.id].status == "failed"
        assert snapshots[snapshot.id].error == ORPHANED_MESSAGE
    assert snapshots[ready.id].status == "ready"
    assert snapshots[failed.id].error == "earlier error"
    assert files == [kept_file.id]

    for run in (queued, running):
        assert runs[run.id].status == "failed"
        assert runs[run.id].error_code == "orphaned"
        assert runs[run.id].finished_at is not None
    assert runs[done.id].status == "succeeded"


async def test_the_app_starts_before_migrations_have_run(database_url: str) -> None:
    async with client_for(create_app(make_settings(database_url))) as client:
        assert (await client.get("/api/v1/health")).status_code == 200
