import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import ColumnElement, Select, select, true
from sqlalchemy.ext.asyncio import AsyncSession

from devpilot.core.errors import AppError
from devpilot.db.models import (
    AgentRun,
    Conversation,
    Message,
    RepositorySnapshot,
    SnapshotStatus,
)
from devpilot.services.auth import local_user_id
from devpilot.services.pagination import Page, newest_first, next_cursor
from devpilot.services.repositories import get_repository, record_connection


@dataclass(frozen=True)
class ConversationSummary:
    id: uuid.UUID
    repository_id: uuid.UUID
    snapshot_id: uuid.UUID
    commit_sha: str
    title: str | None
    created_at: datetime


# `owner_id` is the signed-in user, or None in the modes without users, which see everything.
# It has no default, so that no call can forget it.
async def create_conversation(
    session: AsyncSession, repository_id: uuid.UUID, *, owner_id: uuid.UUID | None
) -> ConversationSummary:
    async with session.begin():
        await get_repository(session, repository_id)
        snapshot = await session.scalar(
            select(RepositorySnapshot)
            .where(
                RepositorySnapshot.repository_id == repository_id,
                RepositorySnapshot.status == SnapshotStatus.READY,
            )
            .order_by(RepositorySnapshot.ingested_at.desc())
            .limit(1)
        )
        if snapshot is None:
            raise AppError(
                409,
                "no-ready-snapshot",
                "Repository not ready",
                "The repository has no successfully ingested snapshot yet.",
            )
        user_id = owner_id or await local_user_id(session)
        conversation = Conversation(
            repository_id=repository_id, snapshot_id=snapshot.id, user_id=user_id
        )
        session.add(conversation)
        # using a repository makes it the user's, even one found in the trending list
        await record_connection(session, user_id, repository_id)
        await session.flush()
    return _summary(conversation, snapshot.commit_sha)


async def list_conversations(
    session: AsyncSession,
    *,
    owner_id: uuid.UUID | None,
    repository_id: uuid.UUID | None,
    limit: int,
    cursor: str | None,
) -> Page[ConversationSummary]:
    query = _with_commit_sha().where(owned_by(owner_id))
    if repository_id is not None:
        query = query.where(Conversation.repository_id == repository_id)
    query = newest_first(
        query, Conversation.created_at, Conversation.id, limit=limit, cursor=cursor
    )
    rows = (await session.execute(query)).all()
    summaries = [_summary(conversation, sha) for conversation, sha in rows]
    return Page(summaries[:limit], next_cursor(summaries, limit))


async def get_conversation(
    session: AsyncSession, conversation_id: uuid.UUID, *, owner_id: uuid.UUID | None
) -> tuple[ConversationSummary, list[Message], AgentRun | None]:
    query = _with_commit_sha().where(Conversation.id == conversation_id, owned_by(owner_id))
    row = (await session.execute(query)).one_or_none()
    if row is None:
        raise AppError(
            404, "conversation-not-found", "Conversation not found", "No such conversation."
        )
    messages = await session.scalars(
        select(Message)
        .where(Message.conversation_id == conversation_id)
        .order_by(Message.created_at, Message.id)
    )
    latest_run = await session.scalar(
        select(AgentRun)
        .where(AgentRun.conversation_id == conversation_id)
        .order_by(AgentRun.created_at.desc(), AgentRun.id.desc())
        .limit(1)
    )
    return _summary(*row), list(messages), latest_run


def owned_by(owner_id: uuid.UUID | None) -> ColumnElement[bool]:
    return true() if owner_id is None else Conversation.user_id == owner_id


def _with_commit_sha() -> Select[Conversation, str]:
    return select(Conversation, RepositorySnapshot.commit_sha).join(
        RepositorySnapshot, RepositorySnapshot.id == Conversation.snapshot_id
    )


def _summary(conversation: Conversation, commit_sha: str) -> ConversationSummary:
    return ConversationSummary(
        id=conversation.id,
        repository_id=conversation.repository_id,
        snapshot_id=conversation.snapshot_id,
        commit_sha=commit_sha,
        title=conversation.title,
        created_at=conversation.created_at,
    )
