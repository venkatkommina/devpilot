import asyncio
import logging
import uuid
from collections.abc import Iterator
from dataclasses import asdict

from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from devpilot.core.config import Settings
from devpilot.db.models import Repository, RepositorySnapshot, SnapshotFile, SnapshotStatus
from devpilot.github.client import GitHubClient, GitHubError
from devpilot.github.tarball import (
    ArchiveContents,
    ArchiveError,
    ArchiveLimits,
    SourceFile,
    read_tarball,
)

BATCH_MAX_FILES = 200
BATCH_MAX_BYTES = 4 * 1024 * 1024
# each ingestion holds a whole repository in memory
MAX_CONCURRENT_INGESTIONS = 2

logger = logging.getLogger(__name__)


class IngestionService:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        github: GitHubClient,
        settings: Settings,
    ) -> None:
        self._session_factory = session_factory
        self._github = github
        self._max_tarball_bytes = settings.ingest_max_tarball_bytes
        self._limits = ArchiveLimits(
            max_files=settings.ingest_max_files,
            max_file_bytes=settings.ingest_max_file_bytes,
            max_uncompressed_bytes=settings.ingest_max_uncompressed_bytes,
        )
        self._slots = asyncio.Semaphore(MAX_CONCURRENT_INGESTIONS)
        # the event loop only keeps weak references to tasks
        self._tasks: set[asyncio.Task[None]] = set()

    def schedule(self, snapshot_id: uuid.UUID) -> None:
        task = asyncio.create_task(self.ingest(snapshot_id))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def wait_until_idle(self) -> None:
        while self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)

    async def shutdown(self) -> None:
        # interrupted snapshots are picked up by the sweeper on the next start
        for task in self._tasks:
            task.cancel()
        await self.wait_until_idle()

    async def ingest(self, snapshot_id: uuid.UUID) -> None:
        async with self._slots:
            try:
                await self._ingest(snapshot_id)
            except (GitHubError, ArchiveError) as exc:
                logger.warning(
                    "ingestion failed",
                    extra={"snapshot_id": str(snapshot_id), "reason": str(exc)},
                )
                await self._mark_failed(snapshot_id, str(exc))
            except Exception:
                logger.exception("ingestion crashed", extra={"snapshot_id": str(snapshot_id)})
                await self._mark_failed(snapshot_id, "Unexpected error during ingestion.")

    async def _ingest(self, snapshot_id: uuid.UUID) -> None:
        claimed = await self._claim(snapshot_id)
        if claimed is None:
            return
        owner, name, sha = claimed

        data = await self._github.download_tarball(
            owner, name, sha, max_bytes=self._max_tarball_bytes
        )
        contents = await asyncio.to_thread(read_tarball, data, self._limits)
        del data

        for batch in _batches(contents.files):
            async with self._session_factory.begin() as session:
                await session.execute(
                    insert(SnapshotFile),
                    [{"snapshot_id": snapshot_id, **asdict(file)} for file in batch],
                )
        await self._mark_ready(snapshot_id, contents)

    async def _claim(self, snapshot_id: uuid.UUID) -> tuple[str, str, str] | None:
        async with self._session_factory.begin() as session:
            claimed = await session.execute(
                update(RepositorySnapshot)
                .where(
                    RepositorySnapshot.id == snapshot_id,
                    RepositorySnapshot.status == SnapshotStatus.PENDING,
                )
                .values(status=SnapshotStatus.INGESTING)
                .returning(RepositorySnapshot.repository_id, RepositorySnapshot.commit_sha)
            )
            row = claimed.one_or_none()
            if row is None:
                return None
            repository = (
                await session.execute(
                    select(Repository.owner, Repository.name).where(
                        Repository.id == row.repository_id
                    )
                )
            ).one()
            return repository.owner, repository.name, row.commit_sha

    async def _mark_ready(self, snapshot_id: uuid.UUID, contents: ArchiveContents) -> None:
        async with self._session_factory.begin() as session:
            await session.execute(
                update(RepositorySnapshot)
                .where(RepositorySnapshot.id == snapshot_id)
                .values(
                    status=SnapshotStatus.READY,
                    file_count=len(contents.files),
                    total_bytes=sum(file.size_bytes for file in contents.files),
                    skipped_file_count=contents.skipped_count,
                    ingested_at=func.now(),
                )
            )
        logger.info(
            "ingestion completed",
            extra={
                "snapshot_id": str(snapshot_id),
                "file_count": len(contents.files),
                "skipped_file_count": contents.skipped_count,
            },
        )

    async def _mark_failed(self, snapshot_id: uuid.UUID, error: str) -> None:
        try:
            async with self._session_factory.begin() as session:
                await session.execute(
                    delete(SnapshotFile).where(SnapshotFile.snapshot_id == snapshot_id)
                )
                await session.execute(
                    update(RepositorySnapshot)
                    .where(RepositorySnapshot.id == snapshot_id)
                    .values(status=SnapshotStatus.FAILED, error=error)
                )
        except Exception:
            logger.exception(
                "could not record ingestion failure", extra={"snapshot_id": str(snapshot_id)}
            )


def _batches(files: list[SourceFile]) -> Iterator[list[SourceFile]]:
    batch: list[SourceFile] = []
    size = 0
    for file in files:
        batch.append(file)
        size += file.size_bytes
        if len(batch) >= BATCH_MAX_FILES or size >= BATCH_MAX_BYTES:
            yield batch
            batch, size = [], 0
    if batch:
        yield batch
