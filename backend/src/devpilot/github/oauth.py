"""The GitHub sign-in exchange. It only finds out who someone is."""

from dataclasses import dataclass
from urllib.parse import urlencode

import httpx
from pydantic import BaseModel, SecretStr, ValidationError

AUTHORIZE_URL = "https://github.com/login/oauth/authorize"
# the one call allowed to github.com rather than api.github.com
TOKEN_URL = "https://github.com/login/oauth/access_token"  # noqa: S105
USER_URL = "https://api.github.com/user"


class OAuthError(Exception):
    pass


@dataclass(frozen=True)
class GitHubIdentity:
    id: int
    login: str


class _Token(BaseModel):
    access_token: SecretStr


class _User(BaseModel):
    id: int
    login: str


class GitHubOAuth:
    def __init__(self, client_id: str, client_secret: SecretStr, *, timeout: float = 10.0) -> None:
        self._client_id = client_id
        self._client_secret = client_secret
        self._http = httpx.AsyncClient(
            timeout=httpx.Timeout(timeout, connect=5.0),
            follow_redirects=False,
            headers={"User-Agent": "devpilot"},
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    def authorize_url(self, *, redirect_uri: str, state: str, code_challenge: str) -> str:
        # no scope: identifying someone needs no access to their account
        query = {
            "client_id": self._client_id,
            "redirect_uri": redirect_uri,
            "state": state,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
        }
        return f"{AUTHORIZE_URL}?{urlencode(query)}"

    async def identify(self, *, code: str, code_verifier: str, redirect_uri: str) -> GitHubIdentity:
        """Trade the code for a token, read who it belongs to, and drop the token."""
        try:
            exchanged = await self._http.post(
                TOKEN_URL,
                headers={"Accept": "application/json"},
                data={
                    "client_id": self._client_id,
                    "client_secret": self._client_secret.get_secret_value(),
                    "code": code,
                    "code_verifier": code_verifier,
                    "redirect_uri": redirect_uri,
                },
            )
            exchanged.raise_for_status()
            # a rejected code is a 200 with an "error" field, which fails validation here
            token = _Token.model_validate_json(exchanged.content).access_token
            described = await self._http.get(
                USER_URL,
                headers={
                    "Accept": "application/vnd.github+json",
                    "Authorization": f"Bearer {token.get_secret_value()}",
                    "X-GitHub-Api-Version": "2022-11-28",
                },
            )
            described.raise_for_status()
            user = _User.model_validate_json(described.content)
        except (httpx.HTTPError, ValidationError) as exc:
            # not chained: the originals can carry the request and what GitHub sent back
            raise OAuthError(f"GitHub sign-in failed: {type(exc).__name__}") from None
        return GitHubIdentity(user.id, user.login)
