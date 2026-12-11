from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from devpilot.core.config import Settings
from devpilot.github.client import GitHubClient
from devpilot.services.ingestion import IngestionService
from devpilot.services.run_manager import RunManager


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


def get_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def get_run_manager(request: Request) -> RunManager:
    manager: RunManager = request.app.state.runs
    return manager


SessionDep = Annotated[AsyncSession, Depends(get_session)]
GitHubDep = Annotated[GitHubClient, Depends(get_github)]
IngestionDep = Annotated[IngestionService, Depends(get_ingestion)]
SettingsDep = Annotated[Settings, Depends(get_settings)]
RunManagerDep = Annotated[RunManager, Depends(get_run_manager)]
LimitParam = Annotated[int, Query(ge=1, le=100)]
