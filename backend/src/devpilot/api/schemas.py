import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

MAX_MESSAGE_CHARS = 4000


class _FromAttributes(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class PageOut[T](_FromAttributes):
    items: list[T]
    next_cursor: str | None


class UserOut(_FromAttributes):
    id: uuid.UUID
    login: str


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


class TrendingRepositoryOut(RepositoryOut):
    # how many different people connected it lately; never who
    user_count: int


class RepositoryListOut(PageOut[RepositoryOut]):
    """The user's own repositories (paged), and on the first page, what others use most."""

    trending: list[TrendingRepositoryOut]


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


class RunSummary(_FromAttributes):
    id: uuid.UUID
    status: str
    error_code: str | None
    error_message: str | None


class ConversationDetail(ConversationOut):
    messages: list[MessageOut]
    latest_run: RunSummary | None


class SubmitMessageRequest(BaseModel):
    content: str = Field(min_length=1, max_length=MAX_MESSAGE_CHARS)

    @field_validator("content")
    @classmethod
    def _has_text(cls, value: str) -> str:
        if not value.strip() or "\x00" in value:
            raise ValueError("must contain text and no NUL characters")
        return value


class RunRef(_FromAttributes):
    id: uuid.UUID
    status: str


class SubmitMessageResponse(_FromAttributes):
    message: MessageOut
    run: RunRef


class ToolCallOut(_FromAttributes):
    id: uuid.UUID
    tool_name: str
    status: str
    latency_ms: int | None


class RunOut(_FromAttributes):
    id: uuid.UUID
    conversation_id: uuid.UUID
    status: str
    provider: str
    model: str
    input_tokens: int
    output_tokens: int
    tool_call_count: int
    error_code: str | None
    error_message: str | None
    started_at: datetime | None
    finished_at: datetime | None
    tool_calls: list[ToolCallOut] = []
