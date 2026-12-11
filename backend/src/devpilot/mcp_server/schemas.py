from datetime import datetime
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

MAX_READ_LINES = 400
MAX_PATH_LENGTH = 1000


class ToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repository: str = Field(
        pattern=r"^[A-Za-z0-9-]{1,39}/[A-Za-z0-9._-]{1,100}$",
        description="Repository as owner/name.",
    )
    commit_sha: str | None = Field(
        None,
        pattern=r"^[0-9a-fA-F]{40}$",
        description="Commit of an ingested snapshot. Defaults to the latest ready one.",
    )

    @model_validator(mode="after")
    def _no_nul_characters(self) -> Self:
        # Postgres can't store or compare them
        if any(isinstance(value, str) and "\x00" in value for value in dict(self).values()):
            raise ValueError("arguments must not contain NUL characters")
        return self


class RepoMetadataInput(ToolInput):
    pass


class ListTreeInput(ToolInput):
    path: str = Field(
        "",
        max_length=MAX_PATH_LENGTH,
        description="Directory to list, relative to the repository root. Empty for the root.",
    )
    depth: int = Field(2, ge=1, le=5, description="How many directory levels to include.")
    max_entries: int = Field(500, ge=1, le=1000, description="Maximum entries to return.")


class ReadFileInput(ToolInput):
    path: str = Field(
        min_length=1,
        max_length=MAX_PATH_LENGTH,
        description="File path relative to the repository root.",
    )
    start_line: int = Field(1, ge=1, le=10_000_000, description="First line to read (1-based).")
    end_line: int | None = Field(
        None,
        ge=1,
        le=10_000_000,
        description=(
            f"Last line to read, inclusive. At most {MAX_READ_LINES} lines per call. "
            f"Defaults to start_line + {MAX_READ_LINES - 1}."
        ),
    )


class SearchInput(ToolInput):
    query: str = Field(
        min_length=2,
        max_length=200,
        description="An identifier, a literal string, or a few words. Not a regular expression.",
    )
    path_glob: str | None = Field(
        None,
        min_length=1,
        max_length=200,
        description=(
            "Only search matching paths, e.g. 'src/**/*.py'. "
            "A pattern without '/' such as '*.py' matches file names in any directory."
        ),
    )
    max_results: int = Field(20, ge=1, le=50, description="Maximum matching lines to return.")


class CommitHistoryInput(ToolInput):
    path: str | None = Field(
        None,
        max_length=MAX_PATH_LENGTH,
        description="Only commits that touched this file or directory.",
    )
    limit: int = Field(20, ge=1, le=50, description="Maximum commits to return.")


class CommitDetailsInput(ToolInput):
    sha: str = Field(
        pattern=r"^[0-9a-fA-F]{7,40}$",
        description="Full or abbreviated commit SHA, as returned by get_commit_history.",
    )


class RepoMetadata(BaseModel):
    full_name: str
    description: str | None
    default_branch: str
    commit_sha: str
    languages: dict[str, int]
    license: str | None
    topics: list[str]
    stars: int
    file_count: int
    ingested_at: datetime


class TreeEntry(BaseModel):
    path: str
    type: Literal["file", "dir"]
    size_bytes: int | None


class RepositoryTree(BaseModel):
    path: str
    entries: list[TreeEntry]
    truncated: bool


class FileContent(BaseModel):
    path: str
    commit_sha: str
    start_line: int
    end_line: int
    total_lines: int
    language: str | None
    content: str
    truncated: bool


class SearchMatch(BaseModel):
    path: str
    line: int
    snippet: str
    score: float


class SearchResults(BaseModel):
    matches: list[SearchMatch]
    truncated: bool


class CommitSummary(BaseModel):
    sha: str
    author_name: str | None
    authored_at: datetime | None
    headline: str


class CommitHistory(BaseModel):
    commits: list[CommitSummary]
    truncated: bool


class ChangedFile(BaseModel):
    path: str
    status: str
    additions: int
    deletions: int
    patch_preview: str | None


class CommitDetails(BaseModel):
    sha: str
    message: str
    author_name: str | None
    authored_at: datetime | None
    files: list[ChangedFile]
    truncated: bool
