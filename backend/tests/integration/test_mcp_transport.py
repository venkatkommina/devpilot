import sys
from collections.abc import AsyncIterator

import httpx2
import pytest
from mcp import Client, StdioServerParameters
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from devpilot.agent.mcp_client import RepositoryContext, ToolCallError, connect
from devpilot.github.client import GitHubClient
from tests.integration.mcp_support import (
    CONTEXT,
    SHA,
    TOKEN,
    URL,
    McpServer,
    add_snapshot,
)

LIST_TOOLS = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}


@pytest.fixture
async def mcp(sessions: async_sessionmaker[AsyncSession]) -> AsyncIterator[McpServer]:
    await add_snapshot(sessions, {"secret.txt": "demo content\n"})
    await add_snapshot(sessions, {"secret.txt": "other content\n"}, name="other", sha="f" * 40)
    github = GitHubClient()
    yield McpServer(sessions, github)
    await github.aclose()


@pytest.mark.parametrize(
    "authorization",
    [
        None,
        "",
        "Bearer ",
        "Bearer wrong",
        f"Bearer {TOKEN.get_secret_value()}x",
        f"Basic {TOKEN.get_secret_value()}",
        TOKEN.get_secret_value(),
    ],
)
@pytest.mark.parametrize("method", ["GET", "POST", "DELETE"])
async def test_rejects_requests_without_the_token(
    mcp: McpServer, authorization: str | None, method: str
) -> None:
    headers = {} if authorization is None else {"Authorization": authorization}

    async with mcp.http() as http:
        response = await http.request(method, "/mcp", json=LIST_TOOLS, headers=headers)

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


async def test_health_needs_no_token(mcp: McpServer) -> None:
    async with mcp.http() as http:
        response = await http.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_rejects_a_foreign_host_header_on_loopback(mcp: McpServer) -> None:
    async with mcp.http(TOKEN.get_secret_value()) as http:
        response = await http.post("/mcp", json=LIST_TOOLS, headers={"Host": "evil.test"})

    assert response.status_code == 421


async def test_a_wrong_token_fails_the_client_without_echoing_it(mcp: McpServer) -> None:
    app = mcp.app()
    transport = httpx2.ASGITransport(app=app)

    async with app.router.lifespan_context(app):
        with pytest.raises(ToolCallError) as excinfo:
            async with connect(URL, SecretStr("stolen-guess"), CONTEXT, transport=transport):
                pass

    assert excinfo.value.code == "UPSTREAM_ERROR"
    assert "stolen-guess" not in str(excinfo.value)


async def test_an_unreachable_server_is_reported() -> None:
    with pytest.raises(ToolCallError, match="UPSTREAM_ERROR"):
        async with connect("http://127.0.0.1:1/mcp", TOKEN, CONTEXT, timeout_seconds=5) as tools:
            await tools.list_tools()


async def test_errors_from_the_caller_are_not_rewrapped(mcp: McpServer) -> None:
    with pytest.raises(Exception) as excinfo:
        async with mcp.agent_tools():
            raise KeyError("mine")

    assert "mine" in repr(excinfo.value)
    assert not isinstance(excinfo.value, ToolCallError)


async def test_agent_sees_tools_without_repository_arguments(mcp: McpServer) -> None:
    async with mcp.agent_tools() as tools:
        listed = await tools.list_tools()

    assert len(listed) == 6
    for tool in listed:
        assert not {"repository", "commit_sha"} & set(tool["function"]["parameters"]["properties"])


@pytest.mark.parametrize(
    "attempt",
    [
        {},
        {"repository": "octo/other"},
        {"commit_sha": "f" * 40},
        {"repository": "octo/other", "commit_sha": "f" * 40},
    ],
)
async def test_the_model_cannot_reach_another_repository(
    mcp: McpServer, attempt: dict[str, str]
) -> None:
    async with mcp.agent_tools() as tools:
        result = await tools.call_tool("read_file", {"path": "secret.txt", **attempt})

    assert result["commit_sha"] == SHA
    assert result["content"] == "1: demo content"


@pytest.mark.parametrize("alias", ["Repository", "repository ", "commitSha"])
async def test_lookalike_arguments_are_rejected(mcp: McpServer, alias: str) -> None:
    async with mcp.agent_tools() as tools:
        with pytest.raises(ToolCallError) as excinfo:
            await tools.call_tool("read_file", {"path": "secret.txt", alias: "octo/other"})

    assert excinfo.value.code == "INVALID_ARGUMENT"


@pytest.mark.parametrize(
    ("name", "arguments", "code"),
    [
        ("read_file", {"path": "nope"}, "NOT_FOUND"),
        ("read_file", {"path": "secret.txt", "end_line": 900}, "LIMIT_EXCEEDED"),
        ("no_such_tool", {}, "INVALID_ARGUMENT"),
    ],
)
async def test_client_maps_errors(
    mcp: McpServer, name: str, arguments: dict[str, object], code: str
) -> None:
    async with mcp.agent_tools() as tools:
        with pytest.raises(ToolCallError) as excinfo:
            await tools.call_tool(name, arguments)

    assert excinfo.value.code == code


async def test_client_reports_a_snapshot_that_does_not_exist(mcp: McpServer) -> None:
    async with mcp.agent_tools(RepositoryContext("octo/demo", "9" * 40)) as tools:
        with pytest.raises(ToolCallError, match="NOT_FOUND"):
            await tools.call_tool("list_repository_tree", {})


async def test_serves_over_stdio(mcp: McpServer, migrated_url: str) -> None:
    server = StdioServerParameters(
        command=sys.executable,
        args=["-m", "devpilot.mcp_server", "--stdio"],
        env={"DATABASE_URL": migrated_url, "LOG_LEVEL": "INFO"},
    )

    async with Client(server, read_timeout_seconds=30) as client:
        tools = (await client.list_tools()).tools
        result = await client.call_tool(
            "read_file", {"repository": "octo/demo", "path": "secret.txt"}
        )

    assert len(tools) == 6
    assert result.structured_content["content"] == "1: demo content"
