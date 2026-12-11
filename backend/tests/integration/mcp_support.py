from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.applications import Starlette

from devpilot.agent.mcp_client import (
    RepositoryContext,
    RepositoryTools,
    connect,
    parse_error,
)
from devpilot.db.models import RepositorySnapshot, SnapshotFile, SnapshotStatus
from devpilot.github.client import GitHubClient
from devpilot.mcp_server.http import create_http_app
from devpilot.mcp_server.server import create_server
from devpilot.mcp_server.tools import Services
from tests.integration.factories import make_repository, make_snapshot

URL = "http://127.0.0.1:8001/mcp"
TOKEN = SecretStr("test-mcp-token")
SHA = "a" * 40
REPOSITORY = "octo/demo"
CONTEXT = RepositoryContext(REPOSITORY, SHA)


async def add_snapshot(
    sessions: async_sessionmaker[AsyncSession],
    files: dict[str, str],
    *,
    name: str = "demo",
    sha: str = SHA,
    status: SnapshotStatus = SnapshotStatus.READY,
) -> RepositorySnapshot:
    async with sessions.begin() as session:
        repository = await make_repository(session, name=name, description="A demo")
        snapshot = await make_snapshot(
            session,
            repository_id=repository.id,
            commit_sha=sha,
            status=status,
            file_count=len(files),
            ingested_at=datetime(2026, 12, 1, tzinfo=UTC),
        )
        for path, content in files.items():
            session.add(
                SnapshotFile(
                    snapshot_id=snapshot.id,
                    path=path,
                    language="python" if path.endswith(".py") else None,
                    size_bytes=len(content.encode()),
                    line_count=len(content.splitlines()),
                    content=content,
                )
            )
    return snapshot


@dataclass
class McpServer:
    sessions: async_sessionmaker[AsyncSession]
    github: GitHubClient

    def app(self) -> Starlette:
        server = create_server(Services(self.sessions, self.github))
        return create_http_app(server, TOKEN, self.sessions, host="127.0.0.1")

    @asynccontextmanager
    async def http(self, token: str | None = None) -> AsyncIterator[httpx2.AsyncClient]:
        app = self.app()
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        async with (
            app.router.lifespan_context(app),
            httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=app),
                base_url="http://127.0.0.1:8001",
                headers=headers,
            ) as http,
        ):
            yield http

    # a plain MCP client, as an external one would connect
    @asynccontextmanager
    async def client(self) -> AsyncIterator[Client]:
        async with (
            self.http(TOKEN.get_secret_value()) as http,
            Client(streamable_http_client(URL, http_client=http)) as client,
        ):
            yield client

    @asynccontextmanager
    async def agent_tools(
        self, context: RepositoryContext = CONTEXT
    ) -> AsyncIterator[RepositoryTools]:
        app = self.app()
        async with (
            app.router.lifespan_context(app),
            connect(URL, TOKEN, context, transport=httpx2.ASGITransport(app=app)) as tools,
        ):
            yield tools

    async def call(self, tool: str, **arguments: Any) -> dict[str, Any]:
        async with self.client() as client:
            result = await client.call_tool(tool, {"repository": REPOSITORY, **arguments})
        assert not result.is_error, result.structured_content
        content: dict[str, Any] = result.structured_content
        return content

    async def error(self, tool: str, **arguments: Any) -> str:
        async with self.client() as client:
            result = await client.call_tool(tool, {"repository": REPOSITORY, **arguments})
        assert result.is_error, result.structured_content
        # clients may validate structured content against the output schema, even on errors
        assert result.structured_content is None
        return parse_error(result).code
