import asyncio
import uuid

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from devpilot.db.models import Repository, RepositorySnapshot, SnapshotFile
from tests.integration.conftest import OTHER_SHA, SHA, Api, FakeGitHub

Sessions = async_sessionmaker[AsyncSession]


async def count(sessions: Sessions, model: type) -> int:
    async with sessions() as session:
        return await session.scalar(select(func.count()).select_from(model)) or 0


async def test_connect_queues_a_snapshot_and_ingests_it(
    api: Api, github: FakeGitHub, sessions: Sessions
) -> None:
    response = await api.connect()

    assert response.status_code == 202
    body = response.json()
    assert body["repository"] == {
        "id": body["repository"]["id"],
        "owner": "octo",
        "name": "demo",
        "default_branch": "main",
        "description": "A demo",
        "html_url": "https://github.com/Octo/Demo",
    }
    assert body["snapshot"]["commit_sha"] == SHA
    assert body["snapshot"]["ref"] == "main"
    assert body["snapshot"]["status"] == "pending"

    await api.wait_for_ingestion()
    snapshot = (await api.client.get(f"/api/v1/snapshots/{body['snapshot']['id']}")).json()
    assert snapshot["status"] == "ready"
    assert snapshot["file_count"] == 2
    assert snapshot["error"] is None
    assert snapshot["ingested_at"]

    async with sessions() as session:
        files = {f.path: f for f in await session.scalars(select(SnapshotFile))}
        stored = (await session.scalars(select(RepositorySnapshot))).one()
    assert set(files) == {"README.md", "src/auth.py"}
    assert files["src/auth.py"].language == "python"
    assert files["src/auth.py"].line_count == 2
    assert stored.skipped_file_count == 2
    assert stored.total_bytes == sum(f.size_bytes for f in files.values())


async def test_connecting_the_same_commit_again_is_idempotent(
    api: Api, github: FakeGitHub, sessions: Sessions
) -> None:
    first = await api.connect()
    await api.wait_for_ingestion()

    second = await api.connect(url="https://github.com/octo/demo.git")

    assert second.status_code == 200
    assert second.json()["snapshot"]["id"] == first.json()["snapshot"]["id"]
    assert second.json()["snapshot"]["status"] == "ready"
    assert await count(sessions, Repository) == 1
    assert await count(sessions, RepositorySnapshot) == 1
    assert github.tarball.call_count == 1


async def test_concurrent_connects_create_one_snapshot(
    api: Api, github: FakeGitHub, sessions: Sessions
) -> None:
    responses = await asyncio.gather(*(api.connect() for _ in range(8)))
    await api.wait_for_ingestion()

    assert sorted(r.status_code for r in responses) == [200] * 7 + [202]
    assert len({r.json()["snapshot"]["id"] for r in responses}) == 1
    assert await count(sessions, Repository) == 1
    assert await count(sessions, RepositorySnapshot) == 1
    assert await count(sessions, SnapshotFile) == 2
    assert github.tarball.call_count == 1


async def test_a_new_commit_gets_a_new_snapshot(
    api: Api, github: FakeGitHub, sessions: Sessions
) -> None:
    first = await api.connect()
    await api.wait_for_ingestion()
    github.commit.respond(text=OTHER_SHA)

    second = await api.connect(ref="dev")
    await api.wait_for_ingestion()

    assert second.status_code == 202
    assert await count(sessions, Repository) == 1
    assert await count(sessions, RepositorySnapshot) == 2
    repository_id = first.json()["repository"]["id"]
    detail = (await api.client.get(f"/api/v1/repositories/{repository_id}")).json()
    assert detail["latest_snapshot"]["commit_sha"] == OTHER_SHA
    assert detail["latest_snapshot"]["ref"] == "dev"
    assert detail["latest_snapshot"]["status"] == "ready"


@pytest.mark.parametrize(
    "url",
    ["http://github.com/octo/demo", "https://gitlab.com/octo/demo", "https://github.com/octo"],
)
async def test_rejects_an_invalid_url_without_calling_github(
    api: Api, github: FakeGitHub, url: str
) -> None:
    response = await api.connect(url=url)

    assert response.status_code == 400
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json()["type"] == "/problems/invalid-repository-url"
    assert github.repository.call_count == 0


async def test_rejects_a_ref_that_would_escape_the_request_path(
    api: Api, github: FakeGitHub
) -> None:
    response = await api.connect(ref="../../../../user")

    assert response.status_code == 400
    assert response.json()["type"] == "/problems/invalid-ref"
    assert github.repository.call_count == 0


@pytest.mark.parametrize("body", [{}, {"url": 5}, {"url": "x" * 301}])
async def test_connect_validates_the_body(api: Api, body: dict[str, object]) -> None:
    response = await api.client.post("/api/v1/repositories", json=body)

    assert response.status_code == 422
    assert response.json()["type"] == "/problems/validation-error"


async def test_unknown_repository_is_404(api: Api, github: FakeGitHub, sessions: Sessions) -> None:
    github.repository.respond(404)

    response = await api.connect()

    assert response.status_code == 404
    assert response.json()["type"] == "/problems/github-repository-not-found"
    assert await count(sessions, Repository) == 0


async def test_private_repository_is_404(api: Api, github: FakeGitHub, sessions: Sessions) -> None:
    github.repository.respond(
        json={
            "owner": {"login": "Octo"},
            "name": "Demo",
            "default_branch": "main",
            "html_url": "https://github.com/Octo/Demo",
            "private": True,
        }
    )

    response = await api.connect()

    assert response.status_code == 404
    assert await count(sessions, Repository) == 0


async def test_unknown_ref_is_404(api: Api, github: FakeGitHub) -> None:
    github.commit.respond(422)

    response = await api.connect(ref="nope")

    assert response.status_code == 404
    assert response.json()["type"] == "/problems/ref-not-found"


async def test_github_failure_is_502(api: Api, github: FakeGitHub) -> None:
    github.repository.respond(401)

    response = await api.connect()

    assert response.status_code == 502
    assert response.json()["type"] == "/problems/github-error"


async def test_github_rate_limit_is_502_with_retry_after(api: Api, github: FakeGitHub) -> None:
    github.repository.respond(429, headers={"retry-after": "120"})

    response = await api.connect()

    assert response.status_code == 502
    assert response.json()["type"] == "/problems/github-rate-limited"
    assert response.headers["retry-after"] == "120"


async def test_repositories_are_paginated_newest_first(api: Api, sessions: Sessions) -> None:
    async with sessions.begin() as session:
        for name in ("one", "two", "three"):
            session.add(
                Repository(owner="o", name=name, default_branch="main", html_url="https://x")
            )
            await session.flush()

    first = (await api.client.get("/api/v1/repositories?limit=2")).json()
    second = (
        await api.client.get(f"/api/v1/repositories?limit=2&cursor={first['next_cursor']}")
    ).json()

    # rows created in one transaction share a timestamp, so this also covers the id tie-break
    names = [item["name"] for item in first["items"] + second["items"]]
    assert sorted(names) == ["one", "three", "two"]
    assert len(first["items"]) == 2
    assert second["next_cursor"] is None


async def test_empty_repository_list(api: Api) -> None:
    response = await api.client.get("/api/v1/repositories")

    assert response.status_code == 200
    assert response.json() == {"items": [], "next_cursor": None, "trending": []}


@pytest.mark.parametrize(
    ("query", "status"),
    [("cursor=garbage", 400), ("cursor=", 400), ("limit=0", 422), ("limit=101", 422)],
)
async def test_rejects_bad_pagination(api: Api, query: str, status: int) -> None:
    response = await api.client.get(f"/api/v1/repositories?{query}")

    assert response.status_code == status
    assert response.headers["content-type"] == "application/problem+json"


@pytest.mark.parametrize("resource", ["repositories", "snapshots"])
async def test_missing_resources_are_404(api: Api, resource: str) -> None:
    response = await api.client.get(f"/api/v1/{resource}/{uuid.uuid4()}")

    assert response.status_code == 404
    assert response.headers["content-type"] == "application/problem+json"
