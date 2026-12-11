import json
from collections.abc import AsyncIterator, Iterator
from typing import Any

import httpx
import pytest
import respx
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from devpilot.github.client import GitHubClient
from tests.integration.mcp_support import SHA, McpServer, add_snapshot

REPO_URL = "https://api.github.com/repos/octo/demo"
OLDER = "b" * 40
GITHUB_TOKEN = "ghp_test_token"
EMAIL = "jane@example.com"


def commit(sha: str, message: str = "Fix token expiry", **extra: Any) -> dict[str, Any]:
    author = {"name": "Jane Doe", "email": EMAIL, "date": "2026-11-02T09:15:00Z"}
    return {
        "sha": sha,
        "commit": {"message": message, "author": author, "committer": author},
        "author": {"login": "jane"},
        **extra,
    }


CHANGE = {
    "filename": "src/auth.py",
    "status": "modified",
    "additions": 3,
    "deletions": 1,
    "patch": "@@ -1 +1,3 @@\n-old\n+new",
}


@pytest.fixture
def github_api() -> Iterator[respx.MockRouter]:
    with respx.mock(assert_all_called=False) as router:
        yield router


@pytest.fixture
async def mcp(sessions: async_sessionmaker[AsyncSession]) -> AsyncIterator[McpServer]:
    await add_snapshot(sessions, {"src/auth.py": "x\n"})
    github = GitHubClient(SecretStr(GITHUB_TOKEN), backoff_seconds=0)
    yield McpServer(sessions, github)
    await github.aclose()


def mock_metadata(router: respx.MockRouter, **overrides: Any) -> None:
    router.get(REPO_URL).respond(
        json={
            "owner": {"login": "Octo"},
            "name": "Demo",
            "default_branch": "main",
            "description": "A demo",
            "html_url": "https://github.com/Octo/Demo",
            "private": False,
            "stargazers_count": 42,
            "topics": ["auth"],
            "license": {"spdx_id": "MIT"},
            **overrides,
        }
    )
    router.get(f"{REPO_URL}/languages").respond(json={"Python": 812})


async def test_gets_repository_metadata(mcp: McpServer, github_api: respx.MockRouter) -> None:
    mock_metadata(github_api)

    result = await mcp.call("get_repo_metadata")

    assert result == {
        "full_name": "Octo/Demo",
        "description": "A demo",
        "default_branch": "main",
        "commit_sha": SHA,
        "languages": {"Python": 812},
        "license": "MIT",
        "topics": ["auth"],
        "stars": 42,
        "file_count": 1,
        "ingested_at": "2026-12-01T00:00:00Z",
    }


@pytest.mark.parametrize("license_", [None, {"spdx_id": "NOASSERTION"}])
async def test_an_unknown_license_is_null(
    mcp: McpServer, github_api: respx.MockRouter, license_: dict[str, str] | None
) -> None:
    mock_metadata(github_api, license=license_)

    assert (await mcp.call("get_repo_metadata"))["license"] is None


async def test_a_repository_made_private_is_not_described(
    mcp: McpServer, github_api: respx.MockRouter
) -> None:
    mock_metadata(github_api, private=True)

    assert await mcp.error("get_repo_metadata") == "NOT_FOUND"


async def test_lists_commits_from_the_pinned_sha(
    mcp: McpServer, github_api: respx.MockRouter
) -> None:
    route = github_api.get(f"{REPO_URL}/commits").respond(
        json=[commit(SHA, f"Fix expiry\n\nSigned-off-by: Jane <{EMAIL}>"), commit(OLDER)]
    )

    result = await mcp.call("get_commit_history", path="src/auth.py", limit=5)

    assert dict(route.calls.last.request.url.params) == {
        "sha": SHA,
        "per_page": "6",
        "path": "src/auth.py",
    }
    assert result["commits"][0] == {
        "sha": SHA,
        "author_name": "Jane Doe",
        "authored_at": "2026-11-02T09:15:00Z",
        "headline": "Fix expiry",
    }
    assert not result["truncated"]
    assert EMAIL not in json.dumps(result)


async def test_truncates_commit_history(mcp: McpServer, github_api: respx.MockRouter) -> None:
    github_api.get(f"{REPO_URL}/commits").respond(json=[commit(SHA), commit(OLDER)])

    result = await mcp.call("get_commit_history", limit=1)

    assert [c["sha"] for c in result["commits"]] == [SHA]
    assert result["truncated"]


async def test_gets_an_ancestor_commit(mcp: McpServer, github_api: respx.MockRouter) -> None:
    message = f"Fix\n\nCo-authored-by: Sam <{EMAIL}>"
    github_api.get(f"{REPO_URL}/commits/bbbbbbb").respond(
        json=commit(OLDER, message, files=[CHANGE])
    )
    compare = github_api.get(f"{REPO_URL}/compare/{OLDER}...{SHA}").respond(
        json={"status": "ahead"}
    )

    result = await mcp.call("get_commit_details", sha="BBBBBBB")

    assert compare.called
    assert result["sha"] == OLDER
    assert result["files"] == [
        {
            "path": "src/auth.py",
            "status": "modified",
            "additions": 3,
            "deletions": 1,
            "patch_preview": CHANGE["patch"],
        }
    ]
    assert not result["truncated"]
    assert EMAIL not in json.dumps(result)


async def test_the_pinned_commit_needs_no_comparison(
    mcp: McpServer, github_api: respx.MockRouter
) -> None:
    github_api.get(f"{REPO_URL}/commits/{SHA}").respond(json=commit(SHA, files=[]))

    assert (await mcp.call("get_commit_details", sha=SHA))["sha"] == SHA


@pytest.mark.parametrize("status", ["behind", "diverged"])
async def test_refuses_commits_outside_the_pinned_history(
    mcp: McpServer, github_api: respx.MockRouter, status: str
) -> None:
    github_api.get(f"{REPO_URL}/commits/{OLDER}").respond(json=commit(OLDER, files=[CHANGE]))
    github_api.get(f"{REPO_URL}/compare/{OLDER}...{SHA}").respond(json={"status": status})

    assert await mcp.error("get_commit_details", sha=OLDER) == "NOT_FOUND"


@pytest.mark.parametrize(
    ("response", "truncated"),
    [
        ({"files": [{**CHANGE, "patch": "+" * 9000}]}, True),
        ({"files": [CHANGE]}, False),
    ],
)
async def test_truncates_large_patches(
    mcp: McpServer, github_api: respx.MockRouter, response: dict[str, Any], truncated: bool
) -> None:
    github_api.get(f"{REPO_URL}/commits/{SHA}").respond(json=commit(SHA, **response))

    result = await mcp.call("get_commit_details", sha=SHA)

    assert result["truncated"] is truncated
    assert len(result["files"][0]["patch_preview"]) <= 2001


async def test_more_pages_of_files_count_as_truncated(
    mcp: McpServer, github_api: respx.MockRouter
) -> None:
    github_api.get(f"{REPO_URL}/commits/{SHA}").respond(
        json=commit(SHA, files=[CHANGE]),
        headers={"link": f'<{REPO_URL}/commits/{SHA}?page=2>; rel="next"'},
    )

    assert (await mcp.call("get_commit_details", sha=SHA))["truncated"]


@pytest.mark.parametrize(
    ("response", "code"),
    [
        (httpx.Response(404), "NOT_FOUND"),
        (httpx.Response(422), "NOT_FOUND"),
        (httpx.Response(429, headers={"retry-after": "3600"}), "RATE_LIMITED"),
        (httpx.Response(503), "UPSTREAM_ERROR"),
        (httpx.Response(200, json={"unexpected": True}), "UPSTREAM_ERROR"),
    ],
)
@pytest.mark.parametrize(
    ("tool", "arguments"),
    [("get_commit_history", {}), ("get_commit_details", {"sha": OLDER})],
)
async def test_github_failures_become_tool_errors(
    mcp: McpServer,
    github_api: respx.MockRouter,
    tool: str,
    arguments: dict[str, str],
    response: httpx.Response,
    code: str,
) -> None:
    github_api.get(url__startswith=f"{REPO_URL}/commits").mock(return_value=response)

    assert await mcp.error(tool, **arguments) == code


@pytest.mark.parametrize(
    "arguments", [{"sha": "abc"}, {"sha": "main"}, {"sha": "../../../user"}, {}]
)
async def test_only_hex_shas_are_accepted(mcp: McpServer, arguments: dict[str, str]) -> None:
    assert await mcp.error("get_commit_details", **arguments) == "INVALID_ARGUMENT"


async def test_history_limit_is_bounded(mcp: McpServer) -> None:
    assert await mcp.error("get_commit_history", limit=51) == "INVALID_ARGUMENT"


async def test_no_database_connection_is_held_during_a_github_call(
    mcp: McpServer, github_api: respx.MockRouter
) -> None:
    engine = mcp.sessions.kw["bind"]
    in_use: list[int] = []

    def respond(request: httpx.Request) -> httpx.Response:
        in_use.append(engine.pool.checkedout())
        return httpx.Response(200, json=[])

    github_api.get(f"{REPO_URL}/commits").mock(side_effect=respond)

    await mcp.call("get_commit_history")

    assert in_use == [0]


async def test_the_github_token_is_never_logged_or_returned(
    mcp: McpServer, github_api: respx.MockRouter, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("DEBUG")
    github_api.get(f"{REPO_URL}/commits").respond(401)

    async with mcp.client() as client:
        result = await client.call_tool("get_commit_history", {"repository": "octo/demo"})

    assert result.is_error
    assert GITHUB_TOKEN not in result.model_dump_json()
    assert GITHUB_TOKEN not in caplog.text
    assert "test-mcp-token" not in caplog.text
