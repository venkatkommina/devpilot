from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI

from devpilot.core.config import Settings

UNREACHABLE_DATABASE_URL = "postgresql+asyncpg://nobody:s3cret-pw@127.0.0.1:1/nothing"


def make_settings(database_url: str = UNREACHABLE_DATABASE_URL) -> Settings:
    return Settings(_env_file=None, app_env="test", database_url=database_url)  # type: ignore[call-arg,arg-type]


@asynccontextmanager
async def client_for(
    app: FastAPI, base_url: str = "http://test"
) -> AsyncIterator[httpx.AsyncClient]:
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url=base_url) as client:
            yield client
