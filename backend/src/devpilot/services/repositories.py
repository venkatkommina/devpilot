import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import distinct, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from devpilot.core.errors import AppError
from devpilot.db.models import (
    Repository,
    RepositoryConnection,
    RepositorySnapshot,
    SnapshotStatus,
    User,
)
from devpilot.github.client import (
    GitHubClient,
    GitHubError,
    GitHubNotFoundError,
    GitHubRateLimitError,
    RepositoryInfo,
)
from devpilot.github.urls import is_valid_ref, parse_repository_url
from devpilot.services.auth import LOCAL_GITHUB_ID, local_user_id
from devpilot.services.ingestion import IngestionService
from devpilot.services.pagination import Page, newest_first, next_cursor

# ADR-036: others' repositories are listed only when enough different people connected them
TRENDING_SIZE = 5
TRENDING_WINDOW = timedelta(days=30)
TRENDING_MIN_USERS = 2


@dataclass(frozen=True)
class Connection:
    repository: Repository
    snapshot: RepositorySnapshot
    queued: bool


@dataclass(frozen=True)
class Trending:
    repository: Repository
    user_count: int


@dataclass(frozen=True)
class RepositoryList:
    page: Page[Repository]
    trending: list[Trending]


@dataclass(frozen=True)
class _Position:
    """What the page cursor is made of: when the user last connected, and the repository."""

    id: uuid.UUID
    created_at: datetime


async def connect_repository(
    session: AsyncSession,
    github: GitHubClient,
    ingestion: IngestionService,
    url: str,
    ref: str | None,
    *,
    owner_id: uuid.UUID | None,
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
        await record_connection(session, owner_id or await local_user_id(session), repository.id)
        snapshot, queued = await _get_or_queue_snapshot(session, repository.id, sha, ref)
    if queued:
        ingestion.schedule(snapshot.id)
    return Connection(repository, snapshot, queued)


async def record_connection(
    session: AsyncSession, user_id: uuid.UUID, repository_id: uuid.UUID
) -> None:
    """Idempotent: the user's repository stays one row, with the time of the latest use."""
    await session.execute(
        insert(RepositoryConnection)
        .values(user_id=user_id, repository_id=repository_id)
        .on_conflict_do_update(
            index_elements=[RepositoryConnection.user_id, RepositoryConnection.repository_id],
            set_={"last_connected_at": func.now()},
        )
    )


# `owner_id` is the signed-in user. Without sign-in (None) there is nobody to separate, so every
# repository is "yours" and nothing is trending.
async def list_repositories(
    session: AsyncSession, *, owner_id: uuid.UUID | None, limit: int, cursor: str | None
) -> RepositoryList:
    if owner_id is None:
        everything = newest_first(
            select(Repository), Repository.created_at, Repository.id, limit=limit, cursor=cursor
        )
        found = list(await session.scalars(everything))
        return RepositoryList(Page(found[:limit], next_cursor(found, limit)), [])

    own = newest_first(
        select(Repository, RepositoryConnection.last_connected_at)
        .join(RepositoryConnection, RepositoryConnection.repository_id == Repository.id)
        .where(RepositoryConnection.user_id == owner_id),
        RepositoryConnection.last_connected_at,
        Repository.id,
        limit=limit,
        cursor=cursor,
    )
    rows = [(repository, at) for repository, at in await session.execute(own)]
    positions = [_Position(repository.id, at) for repository, at in rows]
    page = Page([repository for repository, _ in rows[:limit]], next_cursor(positions, limit))
    # trending is the same on every page, so only the first one carries it
    trending = await trending_repositories(session, owner_id) if cursor is None else []
    return RepositoryList(page, trending)


async def trending_repositories(
    session: AsyncSession,
    user_id: uuid.UUID,
    *,
    size: int = TRENDING_SIZE,
    window: timedelta = TRENDING_WINDOW,
    min_users: int = TRENDING_MIN_USERS,
) -> list[Trending]:
    """The repositories most people connected lately, other than this user's own.

    Counts distinct users with a connection inside the window, never the stand-in user who has no
    sign-in. Ties go to the most recent connection. A repository needs `min_users` of them to be
    listed at all, so one person's choice is never shown to anyone else.
    """
    users = func.count(distinct(RepositoryConnection.user_id))
    latest = func.max(RepositoryConnection.last_connected_at)
    mine = select(RepositoryConnection.repository_id).where(RepositoryConnection.user_id == user_id)
    query = (
        select(Repository, users)
        .join(RepositoryConnection, RepositoryConnection.repository_id == Repository.id)
        .join(User, User.id == RepositoryConnection.user_id)
        .where(
            RepositoryConnection.last_connected_at >= func.now() - window,
            User.github_id != LOCAL_GITHUB_ID,
            Repository.id.not_in(mine),
        )
        .group_by(Repository.id)
        .having(users >= min_users)
        .order_by(users.desc(), latest.desc(), Repository.id.desc())
        .limit(size)
    )
    return [Trending(repository, count) for repository, count in (await session.execute(query))]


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
