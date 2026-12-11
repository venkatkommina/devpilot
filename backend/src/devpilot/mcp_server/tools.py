import asyncio
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from devpilot.db.models import Repository, RepositorySnapshot, SnapshotFile, SnapshotStatus
from devpilot.github.client import GitHubClient
from devpilot.mcp_server import schemas
from devpilot.mcp_server.content import (
    build_tree,
    clip,
    normalize_path,
    preview_changes,
    read_lines,
    redact_emails,
)
from devpilot.mcp_server.errors import ErrorCode, ToolFailure
from devpilot.mcp_server.search import escape_like, search_snapshot

MAX_HEADLINE_CHARS = 200
MAX_MESSAGE_CHARS = 4000


@dataclass(frozen=True)
class Services:
    sessions: async_sessionmaker[AsyncSession]
    github: GitHubClient


@dataclass(frozen=True)
class Snapshot:
    id: uuid.UUID
    owner: str
    name: str
    commit_sha: str
    default_branch: str
    description: str | None
    file_count: int
    ingested_at: datetime


# Returns plain values and closes the session, so no transaction is open during GitHub calls.
async def resolve_snapshot(services: Services, arguments: schemas.ToolInput) -> Snapshot:
    owner, name = arguments.repository.lower().split("/")
    async with services.sessions() as session:
        repository = await session.scalar(
            select(Repository).where(Repository.owner == owner, Repository.name == name)
        )
        if repository is None:
            raise ToolFailure(
                ErrorCode.NOT_FOUND, f"Repository '{arguments.repository}' has not been ingested."
            )
        query = select(RepositorySnapshot).where(RepositorySnapshot.repository_id == repository.id)
        if arguments.commit_sha:
            snapshot = await session.scalar(
                query.where(RepositorySnapshot.commit_sha == arguments.commit_sha.lower())
            )
            if snapshot is None:
                raise ToolFailure(
                    ErrorCode.NOT_FOUND, f"No snapshot of commit {arguments.commit_sha}."
                )
        else:
            snapshot = await session.scalar(
                query.order_by(
                    (RepositorySnapshot.status == SnapshotStatus.READY).desc(),
                    RepositorySnapshot.ingested_at.desc().nulls_last(),
                ).limit(1)
            )
        if snapshot is None or snapshot.status != SnapshotStatus.READY:
            raise ToolFailure(
                ErrorCode.SNAPSHOT_NOT_READY,
                "The repository snapshot is not ready"
                + (f" (status: {snapshot.status})." if snapshot else "."),
            )
    assert snapshot.ingested_at is not None  # noqa: S101
    return Snapshot(
        id=snapshot.id,
        owner=repository.owner,
        name=repository.name,
        commit_sha=snapshot.commit_sha,
        default_branch=repository.default_branch,
        description=repository.description,
        file_count=snapshot.file_count or 0,
        ingested_at=snapshot.ingested_at,
    )


async def get_repo_metadata(
    services: Services, arguments: schemas.RepoMetadataInput
) -> schemas.RepoMetadata:
    snapshot = await resolve_snapshot(services, arguments)
    info, languages = await asyncio.gather(
        services.github.get_repository(snapshot.owner, snapshot.name),
        services.github.get_languages(snapshot.owner, snapshot.name),
    )
    # the token may be able to see a repository that has since been made private
    if info.private:
        raise ToolFailure(ErrorCode.NOT_FOUND, "The repository is no longer public.")
    license_id = info.license.spdx_id if info.license else None
    return schemas.RepoMetadata(
        full_name=f"{info.owner.login}/{info.name}",
        description=info.description,
        default_branch=info.default_branch,
        commit_sha=snapshot.commit_sha,
        languages=languages,
        license=None if license_id == "NOASSERTION" else license_id,
        topics=info.topics,
        stars=info.stargazers_count,
        file_count=snapshot.file_count,
        ingested_at=snapshot.ingested_at,
    )


async def list_repository_tree(
    services: Services, arguments: schemas.ListTreeInput
) -> schemas.RepositoryTree:
    root = normalize_path(arguments.path)
    snapshot = await resolve_snapshot(services, arguments)
    query = select(SnapshotFile.path, SnapshotFile.size_bytes).where(
        SnapshotFile.snapshot_id == snapshot.id
    )
    if root:
        query = query.where(SnapshotFile.path.like(f"{escape_like(root)}/%", escape="\\"))
    async with services.sessions() as session:
        files = [(row.path, row.size_bytes) for row in await session.execute(query)]
    if root and not files:
        raise ToolFailure(
            ErrorCode.NOT_FOUND, f"Directory '{root}' not found at {snapshot.commit_sha[:7]}."
        )
    entries, truncated = build_tree(files, root, arguments.depth, arguments.max_entries)
    return schemas.RepositoryTree(path=root, entries=entries, truncated=truncated)


async def read_file(services: Services, arguments: schemas.ReadFileInput) -> schemas.FileContent:
    path = normalize_path(arguments.path)
    snapshot = await resolve_snapshot(services, arguments)
    async with services.sessions() as session:
        file = await session.scalar(
            select(SnapshotFile).where(
                SnapshotFile.snapshot_id == snapshot.id, SnapshotFile.path == path
            )
        )
    if file is None:
        raise ToolFailure(
            ErrorCode.NOT_FOUND, f"File '{path}' not found at {snapshot.commit_sha[:7]}."
        )
    lines = read_lines(file.content, arguments.start_line, arguments.end_line)
    return schemas.FileContent(
        path=file.path,
        commit_sha=snapshot.commit_sha,
        start_line=lines.start_line,
        end_line=lines.end_line,
        total_lines=lines.total_lines,
        language=file.language,
        content=lines.content,
        truncated=lines.truncated,
    )


async def search_repository(
    services: Services, arguments: schemas.SearchInput
) -> schemas.SearchResults:
    snapshot = await resolve_snapshot(services, arguments)
    return await search_snapshot(
        services.sessions,
        snapshot.id,
        arguments.query,
        arguments.path_glob,
        arguments.max_results,
    )


async def get_commit_history(
    services: Services, arguments: schemas.CommitHistoryInput
) -> schemas.CommitHistory:
    path = normalize_path(arguments.path) if arguments.path else None
    snapshot = await resolve_snapshot(services, arguments)
    # one extra to learn whether there are more
    commits = await services.github.list_commits(
        snapshot.owner,
        snapshot.name,
        snapshot.commit_sha,
        path=path,
        limit=arguments.limit + 1,
    )
    summaries = []
    for item in commits[: arguments.limit]:
        author = item.commit.author
        headline = item.commit.message.partition("\n")[0]
        summaries.append(
            schemas.CommitSummary(
                sha=item.sha,
                author_name=redact_emails(author.name) if author and author.name else None,
                authored_at=author.date if author else None,
                headline=clip(redact_emails(headline), MAX_HEADLINE_CHARS)[0],
            )
        )
    return schemas.CommitHistory(commits=summaries, truncated=len(commits) > arguments.limit)


async def get_commit_details(
    services: Services, arguments: schemas.CommitDetailsInput
) -> schemas.CommitDetails:
    snapshot = await resolve_snapshot(services, arguments)
    owner, name = snapshot.owner, snapshot.name
    commit = await services.github.get_commit(owner, name, arguments.sha.lower())
    # GitHub also serves newer commits, and commits from forks, under this repository
    if commit.sha != snapshot.commit_sha and not await services.github.is_ancestor(
        owner, name, commit.sha, snapshot.commit_sha
    ):
        raise ToolFailure(
            ErrorCode.NOT_FOUND,
            f"Commit {arguments.sha} is not part of the history of {snapshot.commit_sha[:7]}.",
        )
    author = commit.commit.author
    message, message_cut = clip(redact_emails(commit.commit.message), MAX_MESSAGE_CHARS)
    files, files_cut = preview_changes(commit.files)
    return schemas.CommitDetails(
        sha=commit.sha,
        message=message,
        author_name=redact_emails(author.name) if author and author.name else None,
        authored_at=author.date if author else None,
        files=files,
        truncated=message_cut or files_cut or commit.has_more_files,
    )


@dataclass(frozen=True)
class ToolDefinition:
    name: str
    description: str
    input_model: type[schemas.ToolInput]
    output_model: type[BaseModel]
    handler: Callable[[Services, Any], Awaitable[BaseModel]]
    calls_github: bool = False


TOOLS = (
    ToolDefinition(
        "get_repo_metadata",
        "Get an overview of the repository: description, default branch, languages by size, "
        "license, topics, stars and number of files. Useful as a first step. Stars, topics and "
        "languages describe the repository today, not the pinned commit.",
        schemas.RepoMetadataInput,
        schemas.RepoMetadata,
        get_repo_metadata,
        calls_github=True,
    ),
    ToolDefinition(
        "list_repository_tree",
        "List files and directories under a path, to learn the project layout and find exact "
        "file paths. Raise depth to see further down, or list a subdirectory if the result is "
        "truncated.",
        schemas.ListTreeInput,
        schemas.RepositoryTree,
        list_repository_tree,
    ),
    ToolDefinition(
        "read_file",
        "Read a range of lines from one file. Each returned line is prefixed with its line "
        f"number. At most {schemas.MAX_READ_LINES} lines per call; when truncated is true, "
        "call again with a later start_line. Cite only lines you have read with this tool.",
        schemas.ReadFileInput,
        schemas.FileContent,
        read_file,
    ),
    ToolDefinition(
        "search_repository",
        "Search file contents, case-insensitively. Best with an exact identifier or string "
        "such as 'verify_token'; a few descriptive words also work. Returns matching lines "
        "with their file path and line number, best first. Follow up with read_file to see "
        "the surrounding code.",
        schemas.SearchInput,
        schemas.SearchResults,
        search_repository,
    ),
    ToolDefinition(
        "get_commit_history",
        "List commits leading up to the pinned commit, newest first. Pass a path to see only "
        "the commits that changed that file or directory.",
        schemas.CommitHistoryInput,
        schemas.CommitHistory,
        get_commit_history,
        calls_github=True,
    ),
    ToolDefinition(
        "get_commit_details",
        "Get one commit's full message and the files it changed, with a shortened diff for "
        "each. Use it to find out why something changed.",
        schemas.CommitDetailsInput,
        schemas.CommitDetails,
        get_commit_details,
        calls_github=True,
    ),
)
