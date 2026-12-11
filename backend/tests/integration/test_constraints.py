from collections.abc import Awaitable, Callable

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from devpilot.db.models import (
    AgentRun,
    Base,
    Conversation,
    Message,
    RunEvent,
    ToolCall,
)
from tests.integration.factories import (
    make_conversation,
    make_file,
    make_message,
    make_repository,
    make_run,
    make_snapshot,
)

Sessions = async_sessionmaker[AsyncSession]
Violation = Callable[[AsyncSession], Awaitable[None]]


async def duplicate_repository(session: AsyncSession) -> None:
    await make_repository(session, name="same")
    await make_repository(session, name="same")


async def duplicate_commit(session: AsyncSession) -> None:
    first = await make_snapshot(session)
    await make_snapshot(session, repository_id=first.repository_id, commit_sha=first.commit_sha)


async def duplicate_path(session: AsyncSession) -> None:
    snapshot = await make_snapshot(session)
    await make_file(session, snapshot)
    await make_file(session, snapshot)


async def bad_snapshot_status(session: AsyncSession) -> None:
    await make_snapshot(session, status="done")


async def bad_message_role(session: AsyncSession) -> None:
    conversation = await make_conversation(session, await make_snapshot(session))
    await make_message(session, conversation, role="system")


async def bad_run_status(session: AsyncSession) -> None:
    conversation = await make_conversation(session, await make_snapshot(session))
    await make_run(session, conversation, "paused")


async def bad_tool_call_status(session: AsyncSession) -> None:
    conversation = await make_conversation(session, await make_snapshot(session))
    run = await make_run(session, conversation, "running")
    session.add(ToolCall(run_id=run.id, tool_name="read_file", arguments={}, status="maybe"))
    await session.flush()


async def two_active_runs(session: AsyncSession) -> None:
    conversation = await make_conversation(session, await make_snapshot(session))
    await make_run(session, conversation, "queued")
    await make_run(session, conversation, "running")


async def reused_idempotency_key(session: AsyncSession) -> None:
    conversation = await make_conversation(session, await make_snapshot(session))
    await make_run(session, conversation, "succeeded", idempotency_key="k")
    await make_run(session, conversation, "failed", idempotency_key="k")


@pytest.mark.parametrize(
    ("violate", "constraint"),
    [
        (duplicate_repository, "uq_repositories_owner_name"),
        (duplicate_commit, "uq_repository_snapshots_repository_id_commit_sha"),
        (duplicate_path, "uq_snapshot_files_snapshot_id_path"),
        (bad_snapshot_status, "ck_repository_snapshots_status"),
        (bad_message_role, "ck_messages_role"),
        (bad_run_status, "ck_agent_runs_status"),
        (bad_tool_call_status, "ck_tool_calls_status"),
        (two_active_runs, "uq_agent_runs_one_active_per_conversation"),
        (reused_idempotency_key, "uq_agent_runs_conversation_id_idempotency_key"),
    ],
)
async def test_the_database_rejects(
    sessions: Sessions, violate: Violation, constraint: str
) -> None:
    async with sessions() as session:
        with pytest.raises(IntegrityError, match=constraint):
            await violate(session)


async def test_finished_runs_do_not_block_a_new_one(sessions: Sessions) -> None:
    async with sessions.begin() as session:
        conversation = await make_conversation(session, await make_snapshot(session))
        for status in ("succeeded", "failed", "cancelled", "timed_out", "queued"):
            await make_run(session, conversation, status)


async def test_deleting_a_conversation_removes_its_history(sessions: Sessions) -> None:
    async with sessions.begin() as session:
        conversation = await make_conversation(session, await make_snapshot(session))
        run = await make_run(session, conversation, "succeeded")
        await make_message(session, conversation, role="assistant", run_id=run.id)
        session.add(RunEvent(run_id=run.id, type="run.started", payload={}))
        session.add(ToolCall(run_id=run.id, tool_name="read_file", arguments={}))

    async with sessions.begin() as session:
        await session.execute(delete(Conversation).where(Conversation.id == conversation.id))

    async with sessions() as session:
        history: tuple[type[Base], ...] = (Message, AgentRun, RunEvent, ToolCall)
        for model in history:
            assert await session.scalar(select(func.count()).select_from(model)) == 0
