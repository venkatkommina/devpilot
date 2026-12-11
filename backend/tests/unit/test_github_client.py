from collections.abc import AsyncIterator

import httpx
import pytest
import respx
from pydantic import SecretStr

from devpilot.github.client import (
    ArchiveTooLargeError,
    GitHubClient,
    GitHubError,
    GitHubNotFoundError,
    GitHubRateLimitError,
)

REPO_URL = "https://api.github.com/repos/o/r"
TARBALL_URL = f"{REPO_URL}/tarball/{'a' * 40}"
CODELOAD_URL = "https://codeload.github.com/o/r/legacy.tar.gz/abc"
REPOSITORY = {
    "owner": {"login": "O"},
    "name": "R",
    "default_branch": "main",
    "description": None,
    "html_url": "https://github.com/O/R",
    "private": False,
}


@pytest.fixture
async def github() -> AsyncIterator[GitHubClient]:
    client = GitHubClient(SecretStr("ghp_test_token"), backoff_seconds=0)
    yield client
    await client.aclose()


@respx.mock
async def test_gets_repository_metadata_with_the_token(github: GitHubClient) -> None:
    route = respx.get(REPO_URL).respond(json=REPOSITORY)

    info = await github.get_repository("o", "r")

    assert info.owner.login == "O"
    assert info.default_branch == "main"
    assert route.calls.last.request.headers["authorization"] == "Bearer ghp_test_token"


@respx.mock
async def test_sends_no_authorization_header_without_a_token() -> None:
    route = respx.get(REPO_URL).respond(json=REPOSITORY)
    client = GitHubClient()

    await client.get_repository("o", "r")
    await client.aclose()

    assert "authorization" not in route.calls.last.request.headers


@respx.mock
async def test_resolves_a_ref_containing_a_slash(github: GitHubClient) -> None:
    route = respx.get(f"{REPO_URL}/commits/feat/x").respond(text="a" * 40)

    assert await github.resolve_commit("o", "r", "feat/x") == "a" * 40
    assert route.calls.last.request.headers["accept"] == "application/vnd.github.sha"


@pytest.mark.parametrize("status", [404, 422])
@respx.mock
async def test_missing_resources_are_not_retried(github: GitHubClient, status: int) -> None:
    route = respx.get(REPO_URL).respond(status)

    with pytest.raises(GitHubNotFoundError):
        await github.get_repository("o", "r")

    assert route.call_count == 1


@respx.mock
async def test_retries_server_errors_and_timeouts(github: GitHubClient) -> None:
    route = respx.get(REPO_URL).mock(
        side_effect=[
            httpx.Response(502),
            httpx.ReadTimeout("slow"),
            httpx.Response(200, json=REPOSITORY),
        ]
    )

    await github.get_repository("o", "r")

    assert route.call_count == 3


@respx.mock
async def test_gives_up_after_three_attempts(github: GitHubClient) -> None:
    route = respx.get(REPO_URL).respond(503)

    with pytest.raises(GitHubError, match="503"):
        await github.get_repository("o", "r")

    assert route.call_count == 3


@respx.mock
async def test_waits_out_a_short_rate_limit(github: GitHubClient) -> None:
    route = respx.get(REPO_URL).mock(
        side_effect=[
            httpx.Response(429, headers={"retry-after": "0"}),
            httpx.Response(200, json=REPOSITORY),
        ]
    )

    await github.get_repository("o", "r")

    assert route.call_count == 2


@pytest.mark.parametrize(
    ("status", "headers"),
    [
        (429, {"retry-after": "3600"}),
        (403, {"x-ratelimit-remaining": "0", "x-ratelimit-reset": "99999999999"}),
        (429, {}),
    ],
)
@respx.mock
async def test_reports_a_long_rate_limit_without_retrying(
    github: GitHubClient, status: int, headers: dict[str, str]
) -> None:
    route = respx.get(REPO_URL).respond(status, headers=headers)

    with pytest.raises(GitHubRateLimitError):
        await github.get_repository("o", "r")

    assert route.call_count == 1


@respx.mock
async def test_a_plain_403_is_not_a_rate_limit(github: GitHubClient) -> None:
    respx.get(REPO_URL).respond(403, headers={"x-ratelimit-remaining": "4000"})

    with pytest.raises(GitHubError) as excinfo:
        await github.get_repository("o", "r")

    assert not isinstance(excinfo.value, GitHubRateLimitError)


@respx.mock
async def test_tarball_redirect_does_not_carry_the_token(github: GitHubClient) -> None:
    respx.get(TARBALL_URL).respond(302, headers={"location": CODELOAD_URL})
    codeload = respx.get(CODELOAD_URL).respond(content=b"archive")

    data = await github.download_tarball("o", "r", "a" * 40, max_bytes=100)

    assert data == b"archive"
    assert "authorization" not in codeload.calls.last.request.headers


@pytest.mark.parametrize(
    "location",
    [
        "https://evil.test/archive.tar.gz",
        "http://codeload.github.com/archive.tar.gz",
        "https://codeload.github.com.evil.test/a",
        "http://169.254.169.254/latest/meta-data",
    ],
)
@respx.mock
async def test_refuses_redirects_to_other_hosts(github: GitHubClient, location: str) -> None:
    respx.get(TARBALL_URL).respond(302, headers={"location": location})

    with pytest.raises(GitHubError, match="unexpected location"):
        await github.download_tarball("o", "r", "a" * 40, max_bytes=100)


@respx.mock
async def test_stops_a_download_over_the_size_limit(github: GitHubClient) -> None:
    async def chunks() -> AsyncIterator[bytes]:
        for _ in range(10):
            yield b"x" * 50

    # streamed, so there is no Content-Length to check up front
    respx.get(TARBALL_URL).mock(return_value=httpx.Response(200, content=chunks()))

    with pytest.raises(ArchiveTooLargeError):
        await github.download_tarball("o", "r", "a" * 40, max_bytes=100)


@respx.mock
async def test_errors_never_contain_the_token(
    github: GitHubClient, caplog: pytest.LogCaptureFixture
) -> None:
    respx.get(REPO_URL).respond(401)

    with pytest.raises(GitHubError) as excinfo:
        await github.get_repository("o", "r")

    assert "ghp_test_token" not in str(excinfo.value)
    assert "ghp_test_token" not in caplog.text
