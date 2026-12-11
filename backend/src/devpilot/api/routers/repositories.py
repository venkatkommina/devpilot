import uuid

from fastapi import APIRouter, Depends, Response

from devpilot.api.dependencies import GitHubDep, IngestionDep, LimitParam, SessionDep
from devpilot.api.schemas import (
    ConnectRepositoryRequest,
    ConnectRepositoryResponse,
    PageOut,
    RepositoryDetail,
    RepositoryOut,
    SnapshotOut,
)
from devpilot.api.security import rate_limit
from devpilot.services import repositories

router = APIRouter(tags=["repositories"])


@router.post(
    "/repositories",
    status_code=202,
    responses={200: {}},
    dependencies=[Depends(rate_limit)],
)
async def connect_repository(
    body: ConnectRepositoryRequest,
    response: Response,
    session: SessionDep,
    github: GitHubDep,
    ingestion: IngestionDep,
) -> ConnectRepositoryResponse:
    connection = await repositories.connect_repository(
        session, github, ingestion, body.url, body.ref
    )
    if not connection.queued:
        response.status_code = 200
    return ConnectRepositoryResponse.model_validate(connection)


@router.get("/repositories")
async def list_repositories(
    session: SessionDep, limit: LimitParam = 20, cursor: str | None = None
) -> PageOut[RepositoryOut]:
    page = await repositories.list_repositories(session, limit=limit, cursor=cursor)
    return PageOut[RepositoryOut].model_validate(page, from_attributes=True)


@router.get("/repositories/{repository_id}")
async def get_repository(repository_id: uuid.UUID, session: SessionDep) -> RepositoryDetail:
    repository = await repositories.get_repository(session, repository_id)
    latest = await repositories.get_latest_snapshot(session, repository_id)
    return RepositoryDetail(
        **RepositoryOut.model_validate(repository).model_dump(),
        latest_snapshot=SnapshotOut.model_validate(latest) if latest else None,
    )


@router.get("/snapshots/{snapshot_id}")
async def get_snapshot(snapshot_id: uuid.UUID, session: SessionDep) -> SnapshotOut:
    return SnapshotOut.model_validate(await repositories.get_snapshot(session, snapshot_id))
