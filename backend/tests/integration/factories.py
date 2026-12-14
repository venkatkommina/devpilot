import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from devpilot.db.models import (
    AgentRun,
    Base,
    Conversation,
    Message,
    Repository,
    RepositorySnapshot,
    SnapshotFile,
)
from devpilot.services.auth import local_user_id


async def _add[M: Base](session: AsyncSession, row: M) -> M:
    session.add(row)
    await session.flush()
    return row


async def make_repository(session: AsyncSession, **values: Any) -> Repository:
    defaults = {
        "owner": "octo",
        "name": uuid.uuid4().hex,
        "default_branch": "main",
        "html_url": "https://github.com/octo/demo",
    }
    return await _add(session, Repository(**defaults | values))


async def make_snapshot(session: AsyncSession, **values: Any) -> RepositorySnapshot:
    if "repository_id" not in values:
        values["repository_id"] = (await make_repository(session)).id
    defaults = {"commit_sha": uuid.uuid4().hex.ljust(40, "0"), "ref": "main"}
    return await _add(session, RepositorySnapshot(**defaults | values))


async def make_file(
    session: AsyncSession, snapshot: RepositorySnapshot, path: str = "a.py"
) -> SnapshotFile:
    return await _add(
        session,
        SnapshotFile(snapshot_id=snapshot.id, path=path, size_bytes=1, line_count=1, content="x"),
    )


async def make_conversation(session: AsyncSession, snapshot: RepositorySnapshot) -> Conversation:
    return await _add(
        session,
        Conversation(
            repository_id=snapshot.repository_id,
            snapshot_id=snapshot.id,
            user_id=await local_user_id(session),
        ),
    )


async def make_message(session: AsyncSession, conversation: Conversation, **values: Any) -> Message:
    defaults = {"conversation_id": conversation.id, "role": "user", "content": "Where is auth?"}
    return await _add(session, Message(**defaults | values))


async def make_run(
    session: AsyncSession, conversation: Conversation, status: str, **values: Any
) -> AgentRun:
    message = await make_message(session, conversation)
    return await _add(
        session,
        AgentRun(
            conversation_id=conversation.id,
            user_message_id=message.id,
            status=status,
            provider="anthropic",
            model="test",
            **values,
        ),
    )
