from collections.abc import AsyncIterator

import pytest
from mcp import MCPError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from devpilot.db.models import SnapshotStatus
from devpilot.github.client import GitHubClient
from devpilot.mcp_server import search
from tests.integration.mcp_support import REPOSITORY, SHA, McpServer, add_snapshot

AUTH_PY = """import jwt


def verify_token(token: str) -> dict:
    # reject expired tokens
    return jwt.decode(token)
"""
FILES = {
    "README.md": "# Demo\n\nHandles user authentication.\nCoverage is 100% for a_b.\n",
    "src/auth.py": AUTH_PY,
    "src/api/routes.py": "from src.auth import verify_token\n\naXb = 1\n",
    "src_old/legacy.py": "pass\n",
    "big.txt": "".join(f"row {n}\n" for n in range(1, 1001)),
}
TOOL_NAMES = {
    "get_repo_metadata",
    "list_repository_tree",
    "read_file",
    "search_repository",
    "get_commit_history",
    "get_commit_details",
}


@pytest.fixture
async def mcp(sessions: async_sessionmaker[AsyncSession]) -> AsyncIterator[McpServer]:
    await add_snapshot(sessions, FILES)
    github = GitHubClient(backoff_seconds=0)
    yield McpServer(sessions, github)
    await github.aclose()


async def test_lists_six_read_only_tools_with_both_schemas(mcp: McpServer) -> None:
    async with mcp.client() as client:
        tools = (await client.list_tools()).tools

    assert {tool.name for tool in tools} == TOOL_NAMES
    for tool in tools:
        assert tool.description
        assert tool.input_schema["required"][0] == "repository"
        assert tool.output_schema is not None
        assert tool.annotations is not None
        assert tool.annotations.read_only_hint


async def test_an_unknown_tool_is_a_protocol_error(mcp: McpServer) -> None:
    async with mcp.client() as client:
        with pytest.raises(MCPError, match="Unknown tool"):
            await client.call_tool("delete_repository", {})


@pytest.mark.parametrize(
    ("arguments", "code"),
    [
        ({"repository": "octo/missing"}, "NOT_FOUND"),
        ({"repository": "not-a-repository"}, "INVALID_ARGUMENT"),
        ({"commit_sha": "b" * 40}, "NOT_FOUND"),
        ({"commit_sha": "abc"}, "INVALID_ARGUMENT"),
        ({"surprise": True}, "INVALID_ARGUMENT"),
        ({"path": "a\x00b"}, "INVALID_ARGUMENT"),
    ],
)
async def test_common_argument_errors(
    mcp: McpServer, arguments: dict[str, object], code: str
) -> None:
    assert await mcp.error("list_repository_tree", **arguments) == code


async def test_repository_and_sha_are_case_insensitive(mcp: McpServer) -> None:
    result = await mcp.call(
        "read_file", repository="Octo/Demo", commit_sha=SHA.upper(), path="README.md"
    )

    assert result["commit_sha"] == SHA


@pytest.mark.parametrize("status", [SnapshotStatus.PENDING, SnapshotStatus.FAILED])
@pytest.mark.parametrize("pin", [{}, {"commit_sha": "c" * 40}])
async def test_a_snapshot_that_is_not_ready_cannot_be_read(
    mcp: McpServer, status: SnapshotStatus, pin: dict[str, str]
) -> None:
    await add_snapshot(mcp.sessions, {}, name="wip", sha="c" * 40, status=status)

    code = await mcp.error("list_repository_tree", repository="octo/wip", **pin)

    assert code == "SNAPSHOT_NOT_READY"


async def test_lists_the_tree(mcp: McpServer) -> None:
    result = await mcp.call("list_repository_tree", depth=1)

    assert [(e["path"], e["type"]) for e in result["entries"]] == [
        ("README.md", "file"),
        ("big.txt", "file"),
        ("src", "dir"),
        ("src_old", "dir"),
    ]
    assert not result["truncated"]


async def test_lists_a_subdirectory_without_matching_similar_names(mcp: McpServer) -> None:
    result = await mcp.call("list_repository_tree", path="src/")

    assert [e["path"] for e in result["entries"]] == [
        "src/api",
        "src/api/routes.py",
        "src/auth.py",
    ]


async def test_truncates_the_tree(mcp: McpServer) -> None:
    result = await mcp.call("list_repository_tree", max_entries=2)

    assert len(result["entries"]) == 2
    assert result["truncated"]


@pytest.mark.parametrize(
    ("arguments", "code"),
    [
        ({"path": "nope"}, "NOT_FOUND"),
        # "_" must not act as a wildcard that matches "src_old"
        ({"path": "src%"}, "NOT_FOUND"),
        ({"path": "../etc"}, "INVALID_ARGUMENT"),
        ({"depth": 6}, "INVALID_ARGUMENT"),
        ({"max_entries": 1001}, "INVALID_ARGUMENT"),
    ],
)
async def test_tree_errors(mcp: McpServer, arguments: dict[str, object], code: str) -> None:
    assert await mcp.error("list_repository_tree", **arguments) == code


async def test_reads_a_file_range(mcp: McpServer) -> None:
    result = await mcp.call("read_file", path="src/auth.py", start_line=4, end_line=5)

    assert result == {
        "path": "src/auth.py",
        "commit_sha": SHA,
        "start_line": 4,
        "end_line": 5,
        "total_lines": 6,
        "language": "python",
        "content": "4: def verify_token(token: str) -> dict:\n5:     # reject expired tokens",
        "truncated": True,
    }


async def test_a_long_file_is_returned_400_lines_at_a_time(mcp: McpServer) -> None:
    result = await mcp.call("read_file", path="big.txt")

    assert (result["end_line"], result["total_lines"], result["truncated"]) == (400, 1000, True)


@pytest.mark.parametrize(
    ("arguments", "code"),
    [
        ({"path": "missing.py"}, "NOT_FOUND"),
        ({"path": "big.txt", "end_line": 401}, "LIMIT_EXCEEDED"),
        ({"path": "big.txt", "start_line": 0}, "INVALID_ARGUMENT"),
        ({"path": "big.txt", "start_line": 2000}, "INVALID_ARGUMENT"),
        ({"path": "/etc/passwd"}, "INVALID_ARGUMENT"),
        ({}, "INVALID_ARGUMENT"),
    ],
)
async def test_read_file_errors(mcp: McpServer, arguments: dict[str, object], code: str) -> None:
    assert await mcp.error("read_file", **arguments) == code


def locations(result: dict[str, object]) -> list[tuple[str, int]]:
    matches = result["matches"]
    assert isinstance(matches, list)
    return [(m["path"], m["line"]) for m in matches]


async def test_finds_an_identifier_with_line_numbers(mcp: McpServer) -> None:
    result = await mcp.call("search_repository", query="verify_token")

    assert set(locations(result)) == {("src/auth.py", 4), ("src/api/routes.py", 1)}
    assert all(0.7 <= m["score"] <= 1 for m in result["matches"])
    assert not result["truncated"]


async def test_search_ignores_case(mcp: McpServer) -> None:
    result = await mcp.call("search_repository", query="VERIFY_TOKEN(TOKEN")

    assert locations(result)[0] == ("src/auth.py", 4)


async def test_finds_words_from_a_natural_language_query(mcp: McpServer) -> None:
    result = await mcp.call("search_repository", query="where are expired tokens rejected")

    assert locations(result)[0] == ("src/auth.py", 5)
    assert result["matches"][0]["score"] < 0.7


@pytest.mark.parametrize(("query", "line"), [("100%", 4), ("a_b", 4), ("%%", None)])
async def test_wildcard_characters_are_searched_literally(
    mcp: McpServer, query: str, line: int | None
) -> None:
    result = await mcp.call("search_repository", query=query)

    # routes.py contains "aXb", which an unescaped "a_b" would match
    assert locations(result) == ([("README.md", line)] if line else [])


@pytest.mark.parametrize(
    ("glob", "paths"),
    [
        ("src/**/*.py", {"src/auth.py", "src/api/routes.py"}),
        ("auth.py", {"src/auth.py"}),
        ("*.md", set()),
    ],
)
async def test_search_filters_by_glob(mcp: McpServer, glob: str, paths: set[str]) -> None:
    result = await mcp.call("search_repository", query="verify_token", path_glob=glob)

    assert {path for path, _ in locations(result)} == paths


async def test_search_limits_results_and_matches_per_file(mcp: McpServer) -> None:
    limited = await mcp.call("search_repository", query="verify_token", max_results=1)
    per_file = await mcp.call("search_repository", query="row ")

    assert len(limited["matches"]) == 1
    assert limited["truncated"]
    assert len(per_file["matches"]) == search.MAX_MATCHES_PER_FILE
    assert per_file["truncated"]


async def test_the_best_match_does_not_depend_on_max_results(mcp: McpServer) -> None:
    files = {
        # ranks first as a file, but its matching line is a weak one
        "a.py": "x = call(parse_config, other, arguments, here)  # and a long tail\n" * 3,
        "b.py": "parse_config\n",
    }
    await add_snapshot(mcp.sessions, files, name="ranked", sha="d" * 40)

    one = await mcp.call(
        "search_repository", repository="octo/ranked", query="parse_config", max_results=1
    )

    assert locations(one) == [("b.py", 1)]


async def test_substring_search_reaches_past_the_full_text_limit(mcp: McpServer) -> None:
    content = "filler\n" * 50_000 + "needle_at_the_end\n"
    await add_snapshot(mcp.sessions, {"huge.txt": content}, name="huge", sha="d" * 40)

    result = await mcp.call("search_repository", repository="octo/huge", query="needle_at")

    assert locations(result) == [("huge.txt", 50_001)]


async def test_search_only_sees_the_requested_snapshot(mcp: McpServer) -> None:
    await add_snapshot(mcp.sessions, {"other.py": "verify_token\n"}, name="other", sha="e" * 40)

    result = await mcp.call("search_repository", query="verify_token")

    assert "other.py" not in {path for path, _ in locations(result)}


@pytest.mark.parametrize(
    "arguments", [{"query": "a"}, {"query": "x" * 201}, {"query": "ok", "max_results": 51}]
)
async def test_search_argument_errors(mcp: McpServer, arguments: dict[str, object]) -> None:
    assert await mcp.error("search_repository", **arguments) == "INVALID_ARGUMENT"


async def test_a_slow_search_is_cancelled(mcp: McpServer, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(search, "STATEMENT_TIMEOUT_MS", 200)

    async with mcp.sessions.begin() as blocker:
        await blocker.execute(text("LOCK TABLE snapshot_files IN ACCESS EXCLUSIVE MODE"))
        code = await mcp.error("search_repository", query="verify_token")

    assert code == "LIMIT_EXCEEDED"


async def test_an_unexpected_failure_does_not_leak_details(mcp: McpServer) -> None:
    async with mcp.sessions.begin() as session:
        await session.execute(text("ALTER TABLE snapshot_files RENAME TO gone"))

    async with mcp.client() as client:
        with pytest.raises(MCPError) as excinfo:
            await client.call_tool("read_file", {"repository": REPOSITORY, "path": "README.md"})

    assert str(excinfo.value) == "Internal server error"
