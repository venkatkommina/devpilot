import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class _FromAttributes(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class PageOut[T](_FromAttributes):
    items: list[T]
    next_cursor: str | None


class ConnectRepositoryRequest(BaseModel):
    url: str = Field(max_length=300)
    ref: str | None = Field(default=None, min_length=1, max_length=255)


class RepositoryOut(_FromAttributes):
    id: uuid.UUID
    owner: str
    name: str
    default_branch: str
    description: str | None
    html_url: str


class SnapshotOut(_FromAttributes):
    id: uuid.UUID
    commit_sha: str
    ref: str
    status: str
    file_count: int | None
    error: str | None
    created_at: datetime
    ingested_at: datetime | None


class ConnectRepositoryResponse(_FromAttributes):
    repository: RepositoryOut
    snapshot: SnapshotOut


class RepositoryDetail(RepositoryOut):
    latest_snapshot: SnapshotOut | None


class CreateConversationRequest(BaseModel):
    repository_id: uuid.UUID


class ConversationOut(_FromAttributes):
    id: uuid.UUID
    repository_id: uuid.UUID
    snapshot_id: uuid.UUID
    commit_sha: str
    title: str | None
    created_at: datetime


class MessageOut(_FromAttributes):
    id: uuid.UUID
    role: str
    content: str
    run_id: uuid.UUID | None
    citations: list[dict[str, Any]] | None
    created_at: datetime


class ConversationDetail(ConversationOut):
    messages: list[MessageOut]
