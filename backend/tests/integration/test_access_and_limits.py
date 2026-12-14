import uuid
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from devpilot.api.security import ACCESS_KEY_HEADER
from tests.integration.factories import make_conversation, make_run, make_snapshot
from tests.integration.runs_support import runs_api

Sessions = async_sessionmaker[AsyncSession]
KEY = "test-access-key-value"
PUBLIC_PATHS = {"/api/v1/health", "/api/v1/ready"}


async def test_every_endpoint_but_health_needs_the_access_key(
    migrated_url: str, sessions: Sessions
) -> None:
    async with runs_api(migrated_url, sessions, devpilot_access_key=SecretStr(KEY)) as api:
        checked = 0
        for path, operations in api.app.openapi()["paths"].items():
            url = path.replace("{", "").replace("}", "")
            for name in ("conversation_id", "run_id", "repository_id", "snapshot_id"):
                url = url.replace(name, str(uuid.uuid4()))
            for method in operations:
                for headers in ({}, {ACCESS_KEY_HEADER: "wrong"}):
                    response = await api.client.request(method, url, headers=headers)
                    if path in PUBLIC_PATHS:
                        assert response.status_code == 200, path
                    else:
                        assert response.status_code == 401, (method, path)
                        assert response.json()["type"] == "/problems/invalid-access-key"
                        checked += 1
        assert checked >= 20


async def test_the_right_key_is_accepted_and_never_logged(
    migrated_url: str, sessions: Sessions, caplog: pytest.LogCaptureFixture
) -> None:
    async with runs_api(migrated_url, sessions, devpilot_access_key=SecretStr(KEY)) as api:
        headers = {ACCESS_KEY_HEADER: KEY}

        response = await api.submit(headers=dict(headers))
        await api.manager.wait_until_idle()
        run_id = response.json()["run"]["id"]
        events = await api.client.get(f"/api/v1/runs/{run_id}/events", headers=headers)

        assert response.status_code == 202
        assert "run.completed" in events.text
        logged = "".join(str(vars(record)) for record in caplog.records)
        assert KEY not in logged
        assert "test-llm-key" not in logged
        assert "test-mcp-token" not in logged


async def test_requests_that_start_work_are_rate_limited(
    migrated_url: str, sessions: Sessions
) -> None:
    async with runs_api(migrated_url, sessions, rate_limit_per_minute=2) as api:
        for _ in range(2):
            assert (await api.submit(key="same")).status_code == 202

        # a made-up forwarding header doesn't get a fresh allowance
        limited = await api.submit(key="same", headers={"X-Forwarded-For": "9.9.9.9"})

        assert limited.status_code == 429
        assert limited.json()["type"] == "/problems/rate-limited"
        assert 0 < int(limited.headers["retry-after"]) <= 60
        connect = await api.client.post("/api/v1/repositories", json={"url": "x"})
        assert connect.status_code == 429
        assert (await api.client.get("/api/v1/conversations")).status_code == 200
        await api.manager.wait_until_idle()


async def test_behind_a_proxy_each_client_has_its_own_limit(
    migrated_url: str, sessions: Sessions
) -> None:
    async with runs_api(
        migrated_url, sessions, rate_limit_per_minute=1, trusted_proxy_count=1
    ) as api:

        async def submit_from(address: str) -> int:
            response = await api.submit(key="same", headers={"X-Forwarded-For": address})
            return response.status_code

        assert await submit_from("1.1.1.1") == 202
        assert await submit_from("2.2.2.2") == 202
        assert await submit_from("1.1.1.1") == 429
        await api.manager.wait_until_idle()


async def spend_tokens(sessions: Sessions, tokens: int, *, when: datetime) -> None:
    async with sessions.begin() as session:
        conversation = await make_conversation(session, await make_snapshot(session))
        await make_run(
            session,
            conversation,
            "succeeded",
            input_tokens=tokens - 1,
            output_tokens=1,
            created_at=when,
        )


async def test_the_daily_token_budget_stops_new_runs(migrated_url: str, sessions: Sessions) -> None:
    async with runs_api(migrated_url, sessions, daily_token_budget=1000) as api:
        first = (await api.submit(key="before")).json()
        await api.manager.wait_until_idle()
        await spend_tokens(sessions, 560, when=datetime.now(UTC))

        response = await api.submit("Another?")

        assert response.status_code == 429
        assert response.json()["type"] == "/problems/daily-budget-exhausted"
        assert 0 < int(response.headers["retry-after"]) <= 86400
        # a retry of a request that was already accepted still gets its answer
        replay = await api.submit(key="before")
        assert replay.json()["run"]["id"] == first["run"]["id"]


async def test_yesterdays_tokens_do_not_count(migrated_url: str, sessions: Sessions) -> None:
    async with runs_api(migrated_url, sessions, daily_token_budget=1000) as api:
        await spend_tokens(sessions, 5000, when=datetime.now(UTC) - timedelta(days=1))

        assert (await api.submit()).status_code == 202
        await api.manager.wait_until_idle()


async def test_the_current_web_app_still_passes_preflight(
    migrated_url: str, sessions: Sessions
) -> None:
    async with runs_api(migrated_url, sessions, devpilot_access_key=SecretStr(KEY)) as api:
        response = await api.client.options(
            f"/api/v1/conversations/{api.conversation_id}/messages",
            headers={
                "Origin": "http://localhost:3000",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": (
                    "content-type,idempotency-key,last-event-id,x-devpilot-access-key"
                ),
            },
        )

        assert response.status_code == 200
        assert response.headers["access-control-allow-origin"] == "http://localhost:3000"
