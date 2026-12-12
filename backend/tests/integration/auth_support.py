from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import respx
from fastapi import FastAPI

from devpilot.api.app import create_app
from devpilot.core.config import Settings
from devpilot.github.oauth import TOKEN_URL, USER_URL
from tests.conftest import client_for

ALICE = 101
BOB = 202
WEB = "http://ui.test"
CLIENT_SECRET = "oauth-client-secret-value"
ACCESS_TOKEN = "gho_access_token_value"
WRITE_HEADERS = {"Origin": WEB, "X-DevPilot-CSRF": "1"}


def sign_in_settings(**overrides: Any) -> dict[str, Any]:
    return {
        "auth_mode": "github",
        "github_oauth_client_id": "client-id",
        "github_oauth_client_secret": CLIENT_SECRET,
        "allowed_github_ids": f"{ALICE},{BOB}",
        "public_api_url": "http://test",
        "web_app_url": WEB,
        "cors_allowed_origins": WEB,
        **overrides,
    }


class FakeSignIn:
    """GitHub's side of signing in. Set `identity` to choose who comes back."""

    def __init__(self, router: respx.MockRouter) -> None:
        self.identity: tuple[int, str] = (ALICE, "alice")
        self.token = router.post(TOKEN_URL)
        self.token.respond(json={"access_token": ACCESS_TOKEN, "token_type": "bearer"})
        self.user = router.get(USER_URL)
        self.user.mock(side_effect=self._user)

    def _user(self, request: httpx.Request) -> httpx.Response:
        github_id, login = self.identity
        return httpx.Response(200, json={"id": github_id, "login": login, "email": "a@b.test"})


def fake_sign_in() -> Iterator[FakeSignIn]:
    with respx.mock(assert_all_called=False) as router:
        yield FakeSignIn(router)


@asynccontextmanager
async def sign_in_api(
    database_url: str, base_url: str = "http://test", **overrides: Any
) -> AsyncIterator[tuple[httpx.AsyncClient, FastAPI]]:
    values = {"app_env": "test", **sign_in_settings(**overrides)}
    settings = Settings(_env_file=None, database_url=database_url, **values)
    app = create_app(settings)
    async with client_for(app, base_url) as client:
        yield client, app


async def start_sign_in(client: httpx.AsyncClient, **params: str) -> dict[str, str]:
    response = await client.get("/api/v1/auth/github/login", params=params)
    assert response.status_code == 302, response.text
    query = urlsplit(response.headers["location"]).query
    return {name: values[0] for name, values in parse_qs(query).items()}


async def sign_in(client: httpx.AsyncClient, **params: str) -> httpx.Response:
    state = (await start_sign_in(client, **params))["state"]
    return await client.get(
        "/api/v1/auth/github/callback", params={"state": state, "code": "the-code"}
    )


async def cookie_for(client: httpx.AsyncClient, github: FakeSignIn, who: tuple[int, str]) -> str:
    """Signs `who` in and hands back their cookie header, leaving the client signed out."""
    github.identity = who
    response = await sign_in(client)
    assert response.status_code == 303, response.text
    name = next(name for name in client.cookies if name.endswith("devpilot_session"))
    header = f"{name}={client.cookies[name]}"
    client.cookies.clear()
    return header
