import logging

from sqlalchemy import delete, func, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from devpilot.db.models import (
    ACTIVE_RUN_STATUSES,
    AgentRun,
    RepositorySnapshot,
    RunStatus,
    SnapshotFile,
    SnapshotStatus,
)

ORPHANED_MESSAGE = "orphaned: the server restarted before this finished."

logger = logging.getLogger(__name__)


async def sweep_orphaned_work(session_factory: async_sessionmaker[AsyncSession]) -> None:
    # Runs before the app accepts requests. The API is a single instance (ADR-009), so
    # anything still unfinished belongs to a process that no longer exists.
    async with session_factory.begin() as session:
        snapshot_ids = list(
            await session.scalars(
                update(RepositorySnapshot)
                .where(
                    RepositorySnapshot.status.in_(
                        [SnapshotStatus.PENDING, SnapshotStatus.INGESTING]
                    )
                )
                .values(status=SnapshotStatus.FAILED, error=ORPHANED_MESSAGE)
                .returning(RepositorySnapshot.id)
            )
        )
        if snapshot_ids:
            await session.execute(
                delete(SnapshotFile).where(SnapshotFile.snapshot_id.in_(snapshot_ids))
            )
        run_ids = list(
            await session.scalars(
                update(AgentRun)
                .where(AgentRun.status.in_(ACTIVE_RUN_STATUSES))
                .values(
                    status=RunStatus.FAILED,
                    error_code="orphaned",
                    error_message=ORPHANED_MESSAGE,
                    finished_at=func.now(),
                )
                .returning(AgentRun.id)
            )
        )
    if snapshot_ids or run_ids:
        logger.warning(
            "marked orphaned work as failed",
            extra={"snapshots": len(snapshot_ids), "runs": len(run_ids)},
        )
