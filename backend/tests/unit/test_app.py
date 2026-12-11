import json
import logging
from collections.abc import AsyncIterator

import httpx
import pytest
from fastapi import HTTPException

from devpilot.api.app import create_app
from devpilot.core.logging import JsonFormatter
from tests.conftest import client_for, make_settings


@pytest.fixture(autouse=True)
def no_startup_sweep(monkeypatch: pytest.MonkeyPatch) -> None:
    # connecting to the unreachable database would only slow every test down
    async def skip(*_: object) -> None:
        pass

    monkeypatch.setattr("devpilot.api.app.sweep_orphaned_work", skip)


@pytest.fixture
async def client() -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(make_settings())

    @app.get("/test/boom")
    async def boom() -> None:
        raise RuntimeError("secret internal detail")

    @app.get("/test/items/{item_id}")
    async def item(item_id: int) -> int:
        return item_id

    @app.get("/test/teapot")
    async def teapot() -> None:
        raise HTTPException(418, detail="short and stout")

    async with client_for(app) as http_client:
        yield http_client


class CapturingHandler(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.setFormatter(JsonFormatter())
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(self.format(record))


async def test_health(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/v1/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_ready_returns_503_when_the_database_is_unreachable(
    client: httpx.AsyncClient,
) -> None:
    response = await client.get("/api/v1/ready")

    assert response.status_code == 503
    assert response.headers["content-type"] == "application/problem+json"
    body = response.json()
    assert body["type"] == "/problems/not-ready"
    assert body["checks"] == {"database": "unavailable"}
    assert "s3cret-pw" not in response.text


async def test_generates_a_request_id(client: httpx.AsyncClient) -> None:
    first = await client.get("/api/v1/health")
    second = await client.get("/api/v1/health")

    assert first.headers["x-request-id"]
    assert first.headers["x-request-id"] != second.headers["x-request-id"]


async def test_echoes_a_valid_request_id(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/v1/health", headers={"X-Request-ID": "abc-123"})

    assert response.headers["x-request-id"] == "abc-123"


@pytest.mark.parametrize("bad_id", ["has spaces", "x" * 129, '{"inject": 1}'])
async def test_replaces_an_invalid_request_id(client: httpx.AsyncClient, bad_id: str) -> None:
    response = await client.get("/api/v1/health", headers={"X-Request-ID": bad_id})

    assert response.headers["x-request-id"] != bad_id


@pytest.mark.parametrize(
    ("method", "path", "status"),
    [
        ("GET", "/does-not-exist", 404),
        ("POST", "/api/v1/health", 405),
        ("GET", "/test/teapot", 418),
        ("GET", "/test/items/abc", 422),
        ("GET", "/test/boom", 500),
    ],
)
async def test_errors_are_problem_json_with_a_request_id(
    client: httpx.AsyncClient, method: str, path: str, status: int
) -> None:
    response = await client.request(method, path)

    assert response.status_code == status
    assert response.headers["content-type"] == "application/problem+json"
    body = response.json()
    assert body["status"] == status
    assert body["instance"] == path
    assert body["title"]
    assert body["type"]
    assert body["request_id"] == response.headers["x-request-id"]


async def test_validation_errors_do_not_echo_input(client: httpx.AsyncClient) -> None:
    response = await client.get("/test/items/hunter2")

    assert response.json()["errors"][0]["loc"] == ["path", "item_id"]
    assert "hunter2" not in str(response.json()["errors"])


async def test_unhandled_errors_do_not_leak_details(client: httpx.AsyncClient) -> None:
    response = await client.get("/test/boom")

    assert "secret internal detail" not in response.text
    assert "Traceback" not in response.text
    assert "RuntimeError" not in response.text


async def test_errors_keep_cors_headers(client: httpx.AsyncClient) -> None:
    response = await client.get("/test/boom", headers={"Origin": "http://localhost:3000"})

    assert response.headers["access-control-allow-origin"] == "http://localhost:3000"


async def test_browsers_may_read_the_request_id_and_retry_after(client: httpx.AsyncClient) -> None:
    response = await client.get("/test/boom", headers={"Origin": "http://localhost:3000"})

    exposed = {
        name.strip().lower()
        for name in response.headers["access-control-expose-headers"].split(",")
    }
    assert {"x-request-id", "retry-after"} <= exposed


async def test_each_request_is_logged_as_one_json_line(client: httpx.AsyncClient) -> None:
    handler = CapturingHandler()
    logger = logging.getLogger("devpilot.request")
    logger.addHandler(handler)
    try:
        response = await client.get("/api/v1/health?token=hunter2")
    finally:
        logger.removeHandler(handler)

    assert len(handler.lines) == 1
    entry = json.loads(handler.lines[0])
    assert entry["request_id"] == response.headers["x-request-id"]
    assert entry["method"] == "GET"
    assert entry["path"] == "/api/v1/health"
    assert entry["status"] == 200
    assert entry["latency_ms"] >= 0
    assert "hunter2" not in handler.lines[0]
