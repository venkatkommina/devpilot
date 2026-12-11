from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
import httpx2
import pytest
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from devpilot.agent.mcp_client import connect
from devpilot.api.app import create_app
from devpilot.core.config import Settings
from tests.conftest import client_for
from tests.integration.mcp_support import CONTEXT, add_snapshot

TOKEN = SecretStr("embedded-mcp-token")
ACCESS_KEY = "the-access-key"


@pytest.fixture
async def seeded(migrated_url: str, sessions: async_sessionmaker[AsyncSession]) -> str:
    await add_snapshot(sessions, {"a.py": "print('hi')\n"})
    return migrated_url


# a context manager rather than a fixture: anyio scopes must exit in the task that entered them
@asynccontextmanager
async def running_api(database_url: str) -> AsyncIterator[httpx.AsyncClient]:
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        app_env="test",
        database_url=SecretStr(database_url),
        mcp_embedded=True,
        mcp_server_token=TOKEN,
        devpilot_access_key=SecretStr(ACCESS_KEY),
    )
    async with client_for(create_app(settings)) as client:
        yield client


async def test_the_agent_reaches_the_mounted_server_over_mcp(seeded: str) -> None:
    async with running_api(seeded) as api:
        app = api._transport.app  # type: ignore[attr-defined]
        async with connect(
            "http://api.test/mcp", TOKEN, CONTEXT, transport=httpx2.ASGITransport(app=app)
        ) as tools:
            result = await tools.call_tool("read_file", {"path": "a.py"})

    assert "print('hi')" in str(result)


@pytest.mark.parametrize("authorization", [None, "Bearer wrong", f"Bearer {ACCESS_KEY}"])
async def test_the_mounted_server_needs_its_own_token(
    seeded: str, authorization: str | None
) -> None:
    headers = {} if authorization is None else {"Authorization": authorization}
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}

    async with running_api(seeded) as api:
        response = await api.post("/mcp", json=body, headers=headers)

    assert response.status_code == 401


async def test_unknown_paths_are_not_served_without_the_token(seeded: str) -> None:
    async with running_api(seeded) as api:
        assert (await api.get("/anything")).status_code == 401


async def test_the_api_keeps_its_own_routes_and_access_key(seeded: str) -> None:
    async with running_api(seeded) as api:
        assert (await api.get("/api/v1/health")).status_code == 200
        assert (await api.get("/api/v1/repositories")).status_code == 401
        keyed = await api.get("/api/v1/repositories", headers={"X-DevPilot-Access-Key": ACCESS_KEY})
        assert keyed.status_code == 200
