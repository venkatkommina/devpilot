import uuid
from dataclasses import dataclass

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from devpilot.core.errors import AppError
from devpilot.db.models import Repository, RepositorySnapshot, SnapshotStatus
from devpilot.github.client import (
    GitHubClient,
    GitHubError,
    GitHubNotFoundError,
    GitHubRateLimitError,
    RepositoryInfo,
)
from devpilot.github.urls import is_valid_ref, parse_repository_url
from devpilot.services.ingestion import IngestionService
from devpilot.services.pagination import Page, newest_first, next_cursor


@dataclass(frozen=True)
class Connection:
    repository: Repository
    snapshot: RepositorySnapshot
    queued: bool


async def connect_repository(
    session: AsyncSession,
    github: GitHubClient,
    ingestion: IngestionService,
    url: str,
    ref: str | None,
) -> Connection:
    try:
        owner, name = parse_repository_url(url)
    except ValueError as exc:
        raise AppError(400, "invalid-repository-url", "Invalid repository URL", str(exc)) from None
    if ref is not None and not is_valid_ref(ref):
        raise AppError(400, "invalid-ref", "Invalid ref", "The ref is not a valid git ref name.")

    # GitHub is called before the session touches the database, so no transaction waits on it
    info, ref, sha = await _resolve(github, owner, name, ref)

    async with session.begin():
        repository = await _upsert_repository(session, info)
        snapshot, queued = await _get_or_queue_snapshot(session, repository.id, sha, ref)
    if queued:
        ingestion.schedule(snapshot.id)
    return Connection(repository, snapshot, queued)


async def list_repositories(
    session: AsyncSession, *, limit: int, cursor: str | None
) -> Page[Repository]:
    query = newest_first(
        select(Repository), Repository.created_at, Repository.id, limit=limit, cursor=cursor
    )
    rows = list(await session.scalars(query))
    return Page(rows[:limit], next_cursor(rows, limit))


async def get_repository(session: AsyncSession, repository_id: uuid.UUID) -> Repository:
    repository = await session.get(Repository, repository_id)
    if repository is None:
        raise AppError(404, "repository-not-found", "Repository not found", "No such repository.")
    return repository


async def get_latest_snapshot(
    session: AsyncSession, repository_id: uuid.UUID
) -> RepositorySnapshot | None:
    return await session.scalar(
        select(RepositorySnapshot)
        .where(RepositorySnapshot.repository_id == repository_id)
        .order_by(RepositorySnapshot.created_at.desc(), RepositorySnapshot.id.desc())
        .limit(1)
    )


async def get_snapshot(session: AsyncSession, snapshot_id: uuid.UUID) -> RepositorySnapshot:
    snapshot = await session.get(RepositorySnapshot, snapshot_id)
    if snapshot is None:
        raise AppError(404, "snapshot-not-found", "Snapshot not found", "No such snapshot.")
    return snapshot


async def _resolve(
    github: GitHubClient, owner: str, name: str, ref: str | None
) -> tuple[RepositoryInfo, str, str]:
    not_found = AppError(
        404,
        "github-repository-not-found",
        "Repository not found",
        "The repository does not exist or is private.",
    )
    try:
        try:
            info = await github.get_repository(owner, name)
        except GitHubNotFoundError:
            raise not_found from None
        # the token may be able to see private repositories; they are not supported
        if info.private:
            raise not_found
        ref = ref or info.default_branch
        try:
            sha = await github.resolve_commit(info.owner.login, info.name, ref)
        except GitHubNotFoundError:
            raise AppError(
                404, "ref-not-found", "Ref not found", "The ref does not exist in this repository."
            ) from None
    except GitHubRateLimitError as exc:
        headers = {"Retry-After": str(exc.retry_after)} if exc.retry_after is not None else None
        raise AppError(
            502, "github-rate-limited", "GitHub rate limit exceeded", str(exc), headers=headers
        ) from None
    except GitHubError as exc:
        raise AppError(502, "github-error", "GitHub request failed", str(exc)) from None
    return info, ref, sha


async def _upsert_repository(session: AsyncSession, info: RepositoryInfo) -> Repository:
    values = {
        "default_branch": info.default_branch,
        "description": info.description,
        "html_url": info.html_url,
    }
    statement = (
        insert(Repository)
        .values(owner=info.owner.login.lower(), name=info.name.lower(), **values)
        .on_conflict_do_update(
            index_elements=[Repository.owner, Repository.name],
            set_={**values, "updated_at": func.now()},
        )
        .returning(Repository)
    )
    return (await session.scalars(statement, execution_options={"populate_existing": True})).one()


async def _get_or_queue_snapshot(
    session: AsyncSession, repository_id: uuid.UUID, sha: str, ref: str
) -> tuple[RepositorySnapshot, bool]:
    # A concurrent insert of the same commit blocks here until the other transaction
    # commits, then does nothing, so exactly one caller gets a row back.
    created = await session.scalar(
        insert(RepositorySnapshot)
        .values(repository_id=repository_id, commit_sha=sha, ref=ref)
        .on_conflict_do_nothing(
            index_elements=[RepositorySnapshot.repository_id, RepositorySnapshot.commit_sha]
        )
        .returning(RepositorySnapshot)
    )
    if created is not None:
        return created, True

    same_commit = (
        RepositorySnapshot.repository_id == repository_id,
        RepositorySnapshot.commit_sha == sha,
    )
    retried = await session.scalar(
        update(RepositorySnapshot)
        .where(*same_commit, RepositorySnapshot.status == SnapshotStatus.FAILED)
        .values(status=SnapshotStatus.PENDING, error=None, ref=ref)
        .returning(RepositorySnapshot),
        execution_options={"populate_existing": True},
    )
    if retried is not None:
        return retried, True

    existing = await session.scalars(select(RepositorySnapshot).where(*same_commit))
    return existing.one(), False
