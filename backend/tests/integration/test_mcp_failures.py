import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx2
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from devpilot.agent.mcp_client import McpUnavailableError, ToolCallError, connect
from devpilot.github.client import GitHubClient
from tests.integration.mcp_support import CONTEXT, TOKEN, URL, McpServer, add_snapshot


@pytest.fixture
async def server(sessions: async_sessionmaker[AsyncSession]) -> AsyncIterator[McpServer]:
    await add_snapshot(sessions, {"a.py": "x = 1\n"})
    github = GitHubClient(None)
    yield McpServer(sessions, github)
    await github.aclose()


class Breakable(httpx2.AsyncBaseTransport):
    def __init__(self, inner: httpx2.AsyncBaseTransport) -> None:
        self.inner = inner
        self.failure: str | None = None

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        if self.failure == "refused":
            raise httpx2.ConnectError("refused", request=request)
        if self.failure == "unavailable":
            return httpx2.Response(503, request=request)
        return await self.inner.handle_async_request(request)


# not a fixture: the server's task group must be entered and left by the same task
@asynccontextmanager
async def breakable(server: McpServer) -> AsyncIterator[Breakable]:
    app = server.app()
    async with app.router.lifespan_context(app):
        yield Breakable(httpx2.ASGITransport(app=app))


@pytest.mark.parametrize("error", [ValueError("boom"), TimeoutError()])
async def test_errors_from_the_caller_are_not_wrapped(server: McpServer, error: Exception) -> None:
    async with breakable(server) as transport:
        with pytest.raises(type(error)) as excinfo:
            async with connect(URL, TOKEN, CONTEXT, transport=transport):
                raise error

    assert excinfo.value is error


async def test_cancellation_passes_through(server: McpServer) -> None:
    connected = asyncio.Event()

    async with breakable(server) as transport:

        async def wait_forever() -> None:
            async with connect(URL, TOKEN, CONTEXT, transport=transport):
                connected.set()
                await asyncio.sleep(60)

        task = asyncio.create_task(wait_forever())
        await connected.wait()
        task.cancel()

        with pytest.raises(asyncio.CancelledError):
            await task


async def test_an_unreachable_server_cannot_be_connected_to(server: McpServer) -> None:
    async with breakable(server) as transport:
        transport.failure = "refused"

        with pytest.raises(McpUnavailableError):
            async with connect(URL, TOKEN, CONTEXT, transport=transport) as tools:
                await tools.list_tools()


@pytest.mark.parametrize("failure", ["refused", "unavailable"])
async def test_a_server_that_goes_away_is_reported_as_unavailable(
    server: McpServer, failure: str
) -> None:
    async with breakable(server) as transport:
        with pytest.raises(McpUnavailableError):
            async with connect(URL, TOKEN, CONTEXT, transport=transport) as tools:
                transport.failure = failure
                await tools.call_tool("read_file", {"path": "a.py"})


async def test_a_tool_error_is_not_mistaken_for_an_outage(server: McpServer) -> None:
    async with (
        breakable(server) as transport,
        connect(URL, TOKEN, CONTEXT, transport=transport) as tools,
    ):
        with pytest.raises(ToolCallError) as excinfo:
            await tools.call_tool("read_file", {"path": "missing.py"})

    assert not isinstance(excinfo.value, McpUnavailableError)
