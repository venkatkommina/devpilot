import asyncio
import logging
import re
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from urllib.parse import quote

import httpx
from pydantic import BaseModel, SecretStr, ValidationError

API_URL = "https://api.github.com"
API_HOST = "api.github.com"
TARBALL_HOST = "codeload.github.com"

MAX_ATTEMPTS = 3
MAX_REDIRECTS = 3
# longer rate-limit waits are reported to the caller instead of holding the request open
MAX_RATE_LIMIT_WAIT_SECONDS = 10.0
_RETRYABLE_STATUSES = frozenset({500, 502, 503, 504})
_COMMIT_SHA = re.compile(r"[0-9a-f]{40}")

logger = logging.getLogger(__name__)


class GitHubError(Exception):
    pass


class GitHubNotFoundError(GitHubError):
    pass


class GitHubRateLimitError(GitHubError):
    def __init__(self, retry_after: int | None) -> None:
        super().__init__("GitHub rate limit exceeded.")
        self.retry_after = retry_after


class ArchiveTooLargeError(GitHubError):
    pass


class _Owner(BaseModel):
    login: str


class RepositoryInfo(BaseModel):
    owner: _Owner
    name: str
    default_branch: str
    description: str | None = None
    html_url: str
    private: bool


@dataclass(frozen=True)
class _RateLimit:
    retry_after: int | None


class GitHubClient:
    def __init__(
        self,
        token: SecretStr | None = None,
        *,
        backoff_seconds: float = 0.5,
        timeout: float = 20.0,
    ) -> None:
        self._token = token
        self._backoff_seconds = backoff_seconds
        self._http = httpx.AsyncClient(
            timeout=httpx.Timeout(timeout, connect=5.0),
            headers={"User-Agent": "devpilot", "X-GitHub-Api-Version": "2022-11-28"},
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    async def get_repository(self, owner: str, name: str) -> RepositoryInfo:
        async with self._get(f"{API_URL}/repos/{owner}/{name}") as response:
            await response.aread()
        try:
            return RepositoryInfo.model_validate_json(response.content)
        except ValidationError:
            raise GitHubError("GitHub returned an unexpected repository response.") from None

    async def resolve_commit(self, owner: str, name: str, ref: str) -> str:
        url = f"{API_URL}/repos/{owner}/{name}/commits/{quote(ref, safe='/')}"
        async with self._get(url, accept="application/vnd.github.sha") as response:
            await response.aread()
        sha = response.text.strip()
        if not _COMMIT_SHA.fullmatch(sha):
            raise GitHubError("GitHub returned an unexpected commit response.")
        return sha

    async def download_tarball(self, owner: str, name: str, sha: str, *, max_bytes: int) -> bytes:
        url = f"{API_URL}/repos/{owner}/{name}/tarball/{sha}"
        too_large = ArchiveTooLargeError(f"Repository archive is larger than {max_bytes} bytes.")
        data = bytearray()
        async with self._get(url) as response:
            if int(response.headers.get("content-length", 0)) > max_bytes:
                raise too_large
            try:
                async for chunk in response.aiter_bytes():
                    data += chunk
                    if len(data) > max_bytes:
                        raise too_large
            except httpx.HTTPError as exc:
                raise GitHubError("The archive download was interrupted.") from exc
        return bytes(data)

    @asynccontextmanager
    async def _get(
        self, url: str, *, accept: str = "application/vnd.github+json"
    ) -> AsyncIterator[httpx.Response]:
        response = await self._send_following_redirects(httpx.URL(url), accept)
        try:
            yield response
        finally:
            await response.aclose()

    async def _send_following_redirects(self, url: httpx.URL, accept: str) -> httpx.Response:
        for _ in range(MAX_REDIRECTS + 1):
            response = await self._send_with_retries(url, accept)
            if not response.is_redirect:
                return response
            await response.aclose()
            url = url.join(response.headers.get("location", ""))
            if url.scheme != "https" or url.host not in {API_HOST, TARBALL_HOST}:
                raise GitHubError("GitHub redirected to an unexpected location.")
        raise GitHubError("GitHub redirected too many times.")

    async def _send_with_retries(self, url: httpx.URL, accept: str) -> httpx.Response:
        headers = {"Accept": accept}
        if self._token is not None and url.host == API_HOST:
            headers["Authorization"] = f"Bearer {self._token.get_secret_value()}"

        for attempt in range(1, MAX_ATTEMPTS + 1):
            last_attempt = attempt == MAX_ATTEMPTS
            delay = self._backoff_seconds * 2 ** (attempt - 1)
            try:
                request = self._http.build_request("GET", url, headers=headers)
                response = await self._http.send(request, stream=True)
            except httpx.TransportError as exc:
                if last_attempt:
                    raise GitHubError("Could not reach GitHub.") from exc
                logger.warning("github request failed", extra={"error": type(exc).__name__})
                await asyncio.sleep(delay)
                continue

            if response.is_success or response.is_redirect:
                return response
            await response.aclose()

            if rate_limit := _rate_limit(response):
                wait = rate_limit.retry_after
                if last_attempt or wait is None or wait > MAX_RATE_LIMIT_WAIT_SECONDS:
                    raise GitHubRateLimitError(wait)
                delay = wait
            elif response.status_code not in _RETRYABLE_STATUSES or last_attempt:
                raise _error_for(response)

            logger.warning("retrying github request", extra={"status": response.status_code})
            await asyncio.sleep(delay)

        raise AssertionError("unreachable")


def _rate_limit(response: httpx.Response) -> _RateLimit | None:
    if response.status_code not in {403, 429}:
        return None
    if retry_after := response.headers.get("retry-after"):
        return _RateLimit(int(retry_after) if retry_after.isdigit() else None)
    if response.headers.get("x-ratelimit-remaining") == "0":
        reset = response.headers.get("x-ratelimit-reset", "")
        return _RateLimit(max(0, int(reset) - int(time.time())) if reset.isdigit() else None)
    return _RateLimit(None) if response.status_code == 429 else None


def _error_for(response: httpx.Response) -> GitHubError:
    # the commits endpoint answers 422 for a ref that doesn't exist
    if response.status_code in {404, 422}:
        return GitHubNotFoundError("Not found on GitHub.")
    if response.status_code == 401:
        return GitHubError("GitHub rejected the configured token.")
    if response.status_code == 409:
        return GitHubError("The repository is empty.")
    return GitHubError(f"GitHub returned status {response.status_code}.")
