from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from devpilot.github.client import GitHubClient
from devpilot.services.ingestion import IngestionService


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    factory: async_sessionmaker[AsyncSession] = request.app.state.session_factory
    async with factory() as session:
        yield session


def get_github(request: Request) -> GitHubClient:
    client: GitHubClient = request.app.state.github
    return client


def get_ingestion(request: Request) -> IngestionService:
    service: IngestionService = request.app.state.ingestion
    return service


SessionDep = Annotated[AsyncSession, Depends(get_session)]
GitHubDep = Annotated[GitHubClient, Depends(get_github)]
IngestionDep = Annotated[IngestionService, Depends(get_ingestion)]
LimitParam = Annotated[int, Query(ge=1, le=100)]
