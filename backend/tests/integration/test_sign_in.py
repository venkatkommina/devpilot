import base64
import hashlib
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from devpilot.api.routers.auth import safe_next
from devpilot.db.models import AuthSession, User
from tests.integration.auth_support import (
    ACCESS_TOKEN,
    ALICE,
    BOB,
    CLIENT_SECRET,
    WEB,
    WRITE_HEADERS,
    FakeSignIn,
    fake_sign_in,
    sign_in,
    sign_in_api,
    start_sign_in,
)

Sessions = async_sessionmaker[AsyncSession]
ME = "/api/v1/auth/me"
CALLBACK = "/api/v1/auth/github/callback"
LOGOUT = "/api/v1/auth/logout"
OPEN_PATHS = {
    "/api/v1/health",
    "/api/v1/ready",
    "/api/v1/auth/github/login",
    CALLBACK,
    LOGOUT,
}


@pytest.fixture
def github() -> Iterator[FakeSignIn]:
    yield from fake_sign_in()


async def rows[T](sessions: Sessions, model: type[T]) -> list[T]:
    async with sessions() as session:
        return list(await session.scalars(select(model)))


async def test_signing_in_creates_a_session(
    migrated_url: str, sessions: Sessions, github: FakeSignIn, caplog: pytest.LogCaptureFixture
) -> None:
    async with sign_in_api(migrated_url) as (client, _):
        login = await client.get("/api/v1/auth/github/login", params={"next": "/conversations/1"})
        location = login.headers["location"]
        query = {k: v[0] for k, v in parse_qs(location.split("?", 1)[1]).items()}
        oauth_cookie = login.headers["set-cookie"].lower()

        finished = await client.get(CALLBACK, params={"state": query["state"], "code": "the-code"})
        me = await client.get(ME)

        assert location.startswith("https://github.com/login/oauth/authorize?")
        assert query["redirect_uri"] == "http://test/api/v1/auth/github/callback"
        assert query["code_challenge_method"] == "S256"
        assert "scope" not in query
        assert "httponly" in oauth_cookie and "samesite=lax" in oauth_cookie
        assert "max-age=600" in oauth_cookie

        exchanged = parse_qs(github.token.calls.last.request.content.decode())
        verifier = exchanged["code_verifier"][0]
        digest = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        assert digest.decode().rstrip("=") == query["code_challenge"]
        assert exchanged["client_secret"] == [CLIENT_SECRET]
        assert github.user.calls.last.request.headers["authorization"] == f"Bearer {ACCESS_TOKEN}"

        assert finished.status_code == 303
        assert finished.headers["location"] == f"{WEB}/conversations/1"
        assert me.json() == {"id": me.json()["id"], "login": "alice"}
        assert me.headers["cache-control"] == "no-store"
        assert "devpilot_oauth" not in client.cookies

        token = client.cookies["devpilot_session"]
        [stored] = await rows(sessions, AuthSession)
        assert stored.token_hash == hashlib.sha256(token.encode()).digest()
        lifetime = stored.expires_at - datetime.now(UTC)
        assert timedelta(days=6, hours=23) < lifetime <= timedelta(days=7)
        logged = "".join(str(vars(record)) for record in caplog.records)
        for secret in (CLIENT_SECRET, ACCESS_TOKEN, "the-code", token, verifier):
            assert secret not in logged


async def test_signing_in_again_updates_the_same_user(
    migrated_url: str, sessions: Sessions, github: FakeSignIn
) -> None:
    async with sign_in_api(migrated_url) as (client, _):
        await sign_in(client)
        github.identity = (ALICE, "alice-renamed")
        await sign_in(client)

        [user] = await rows(sessions, User)
        assert (user.github_id, user.login) == (ALICE, "alice-renamed")
        assert len(await rows(sessions, AuthSession)) == 2


@pytest.mark.parametrize("case", ["no cookie", "wrong state", "no state"])
async def test_a_callback_this_browser_did_not_start_is_refused(
    migrated_url: str, sessions: Sessions, github: FakeSignIn, case: str
) -> None:
    async with sign_in_api(migrated_url) as (client, _):
        state = (await start_sign_in(client))["state"]
        if case == "no cookie":
            client.cookies.clear()
        sent = {"wrong state": "someone-elses", "no state": ""}.get(case, state)

        response = await client.get(CALLBACK, params={"state": sent, "code": "the-code"})

        assert response.headers["location"] == f"{WEB}/?auth_error=expired"
        assert not github.token.called
        assert await rows(sessions, AuthSession) == []


async def test_only_listed_accounts_get_in(
    migrated_url: str, sessions: Sessions, github: FakeSignIn
) -> None:
    github.identity = (999, "stranger")
    async with sign_in_api(migrated_url) as (client, _):
        response = await sign_in(client)

        assert response.headers["location"] == f"{WEB}/?auth_error=not_allowed"
        assert "devpilot_session" not in client.cookies
        assert await rows(sessions, User) == []
        assert await rows(sessions, AuthSession) == []


@pytest.mark.parametrize("allowed_ids", ["", f"{ALICE},{BOB}"])
async def test_open_sign_in_lets_in_an_account_that_is_not_listed(
    migrated_url: str, sessions: Sessions, github: FakeSignIn, allowed_ids: str
) -> None:
    github.identity = (999, "stranger")
    # the list is ignored when sign-in is open, whether it is empty or names other people
    async with sign_in_api(
        migrated_url, allow_any_github_user=True, allowed_github_ids=allowed_ids
    ) as (client, _):
        response = await sign_in(client)

        assert response.status_code == 303
        assert response.headers["location"] == f"{WEB}/"
        assert "devpilot_session" in client.cookies
        me = await client.get(ME)
        assert me.status_code == 200
        assert me.json()["login"] == "stranger"
        [user] = await rows(sessions, User)
        assert (user.github_id, user.login) == (999, "stranger")
        assert len(await rows(sessions, AuthSession)) == 1


async def test_a_session_from_open_sign_in_ends_when_the_list_applies_again(
    migrated_url: str, github: FakeSignIn
) -> None:
    github.identity = (999, "stranger")
    async with sign_in_api(migrated_url, allow_any_github_user=True) as (client, app):
        await sign_in(client)
        assert (await client.get(ME)).status_code == 200

        app.state.settings = app.state.settings.model_copy(update={"allow_any_github_user": False})

        assert (await client.get(ME)).status_code == 401


@pytest.mark.parametrize("failure", ["rejected code", "token outage", "user outage", "cancelled"])
async def test_a_failure_at_github_signs_nobody_in(
    migrated_url: str, sessions: Sessions, github: FakeSignIn, failure: str
) -> None:
    if failure == "rejected code":
        github.token.respond(json={"error": "bad_verification_code"})
    if failure == "token outage":
        github.token.respond(502)
    if failure == "user outage":
        github.user.mock(side_effect=None)
        github.user.respond(503)
    async with sign_in_api(migrated_url) as (client, _):
        state = (await start_sign_in(client))["state"]
        params = {"state": state, "code": "the-code"}
        if failure == "cancelled":
            params = {"state": state, "error": "access_denied"}

        response = await client.get(CALLBACK, params=params)

        assert response.headers["location"] == f"{WEB}/?auth_error=github_error"
        assert await rows(sessions, AuthSession) == []


@pytest.mark.parametrize(
    ("given", "used"),
    [
        ("/", "/"),
        ("/repositories/1?tab=a", "/repositories/1?tab=a"),
        ("", "/"),
        ("https://evil.test", "/"),
        ("//evil.test", "/"),
        ("/\\evil.test", "/"),
        ("/\t/evil.test", "/"),
        ("/\r\nSet-Cookie: a=b", "/"),
        ("/" + "a" * 600, "/"),
    ],
)
def test_next_stays_on_the_web_app(given: str, used: str) -> None:
    assert safe_next(given) == used


async def test_logout_ends_the_session(
    migrated_url: str, sessions: Sessions, github: FakeSignIn
) -> None:
    async with sign_in_api(migrated_url) as (client, _):
        await sign_in(client)
        token = client.cookies["devpilot_session"]

        response = await client.post(LOGOUT, headers=WRITE_HEADERS)

        assert response.status_code == 204
        assert "devpilot_session" not in client.cookies
        assert await rows(sessions, AuthSession) == []
        replayed = await client.get(ME, headers={"Cookie": f"devpilot_session={token}"})
        assert replayed.status_code == 401
        assert replayed.json()["type"] == "/problems/not-signed-in"
        assert (await client.post(LOGOUT, headers=WRITE_HEADERS)).status_code == 204


async def test_an_expired_session_is_refused_and_later_deleted(
    migrated_url: str, sessions: Sessions, github: FakeSignIn
) -> None:
    async with sign_in_api(migrated_url) as (client, _):
        await sign_in(client)
        async with sessions.begin() as session:
            await session.execute(
                update(AuthSession).values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
            )

        assert (await client.get(ME)).status_code == 401
        assert len(await rows(sessions, AuthSession)) == 1

    async with sign_in_api(migrated_url):
        assert await rows(sessions, AuthSession) == []


async def test_leaving_the_allowlist_cuts_off_an_open_session(
    migrated_url: str, github: FakeSignIn
) -> None:
    async with sign_in_api(migrated_url) as (client, app):
        await sign_in(client)
        assert (await client.get(ME)).status_code == 200

        app.state.settings = app.state.settings.model_copy(update={"allowed_github_ids": str(BOB)})

        assert (await client.get(ME)).status_code == 401


async def test_every_endpoint_needs_a_session(migrated_url: str, github: FakeSignIn) -> None:
    async with sign_in_api(migrated_url) as (client, app):
        checked = 0
        for path, operations in app.openapi()["paths"].items():
            if path in OPEN_PATHS:
                continue
            url = path
            for name in ("conversation_id", "run_id", "repository_id", "snapshot_id"):
                url = url.replace("{" + name + "}", str(uuid.uuid4()))
            for method in operations:
                response = await client.request(method, url, headers=WRITE_HEADERS)
                assert response.status_code == 401, (method, path)
                assert response.json()["type"] == "/problems/not-signed-in"
                checked += 1
        assert checked >= 11


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"X-DevPilot-CSRF": "1"},
        {"Origin": WEB},
        {"Origin": "http://evil.ui.test", "X-DevPilot-CSRF": "1"},
    ],
)
async def test_writes_must_come_from_the_web_app(
    migrated_url: str, sessions: Sessions, github: FakeSignIn, headers: dict[str, str]
) -> None:
    async with sign_in_api(migrated_url) as (client, _):
        await sign_in(client)

        for path in ("/api/v1/repositories", f"/api/v1/runs/{uuid.uuid4()}/cancel", LOGOUT):
            response = await client.post(path, json={"url": "x"}, headers=headers)
            assert response.status_code == 403, path
            assert response.json()["type"] == "/problems/csrf-rejected"

        assert len(await rows(sessions, AuthSession)) == 1
        assert (await client.get("/api/v1/repositories")).status_code == 200
        allowed = await client.post(
            "/api/v1/repositories", json={"url": "x"}, headers=WRITE_HEADERS
        )
        assert allowed.json()["type"] == "/problems/invalid-repository-url"


async def test_only_the_web_app_may_send_cookies_cross_origin(migrated_url: str) -> None:
    preflight = {
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "content-type,x-devpilot-csrf,idempotency-key",
    }
    async with sign_in_api(migrated_url) as (client, _):
        ours = await client.options("/api/v1/repositories", headers={"Origin": WEB, **preflight})
        theirs = await client.options(
            "/api/v1/repositories", headers={"Origin": "http://evil.test", **preflight}
        )

        assert ours.status_code == 200
        assert ours.headers["access-control-allow-origin"] == WEB
        assert ours.headers["access-control-allow-credentials"] == "true"
        assert "x-devpilot-csrf" in ours.headers["access-control-allow-headers"].lower()
        assert theirs.status_code == 400
        assert "access-control-allow-origin" not in theirs.headers


async def test_production_cookies_are_secure_and_bound_to_the_host(
    migrated_url: str, github: FakeSignIn
) -> None:
    async with sign_in_api(
        migrated_url,
        "https://api.test",
        app_env="production",
        public_api_url="https://api.test",
        web_app_url="https://ui.test",
        cors_allowed_origins="https://ui.test",
    ) as (client, _):
        response = await sign_in(client)

        cookie = next(
            value
            for value in response.headers.get_list("set-cookie")
            if value.startswith("__Host-devpilot_session=")
        ).lower()
        for attribute in ("secure", "httponly", "samesite=lax", "path=/", "max-age=604800"):
            assert attribute in cookie
        assert "domain=" not in cookie
        assert (await client.get(ME)).status_code == 200


async def test_sign_in_attempts_are_rate_limited(migrated_url: str, github: FakeSignIn) -> None:
    async with sign_in_api(migrated_url, rate_limit_per_minute=2) as (client, _):
        for _ in range(2):
            assert (await client.get("/api/v1/auth/github/login")).status_code == 302

        limited = await client.get("/api/v1/auth/github/login")

        assert limited.status_code == 429
        assert int(limited.headers["retry-after"]) > 0


async def test_there_are_no_sign_in_routes_in_other_modes(migrated_url: str) -> None:
    async with sign_in_api(migrated_url, auth_mode="none") as (client, _):
        assert (await client.get(ME)).status_code == 404
        assert (await client.get("/api/v1/auth/github/login")).status_code == 404
        # no cookie, origin or header is asked for without sign-in
        response = await client.post("/api/v1/repositories", json={"url": "x"})
        assert response.json()["type"] == "/problems/invalid-repository-url"
