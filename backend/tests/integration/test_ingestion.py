import hashlib
import logging

import httpx
import pytest
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from devpilot.api.app import create_app
from devpilot.db.models import SnapshotFile
from devpilot.services import ingestion
from tests.archives import member, tarball
from tests.conftest import client_for, make_settings
from tests.integration.conftest import Api, FakeGitHub

Sessions = async_sessionmaker[AsyncSession]


async def file_count(sessions: Sessions) -> int:
    async with sessions() as session:
        return await session.scalar(select(func.count()).select_from(SnapshotFile)) or 0


async def connect_and_wait(api: Api) -> dict[str, object]:
    response = await api.connect()
    assert response.status_code == 202
    await api.wait_for_ingestion()
    snapshot_id = response.json()["snapshot"]["id"]
    snapshot: dict[str, object] = (await api.client.get(f"/api/v1/snapshots/{snapshot_id}")).json()
    return snapshot


@pytest.mark.parametrize(
    ("archive_response", "error"),
    [
        (httpx.Response(404), "Not found on GitHub."),
        (httpx.Response(500), "GitHub returned status 500."),
        (httpx.Response(200, content=b"garbage"), "Repository archive is corrupt."),
        (
            httpx.Response(200, content=tarball(member("../../etc/passwd", b"x"))),
            "Repository archive contains an unsafe path.",
        ),
    ],
)
async def test_failures_are_recorded_on_the_snapshot(
    api: Api, github: FakeGitHub, sessions: Sessions, archive_response: httpx.Response, error: str
) -> None:
    github.tarball.mock(return_value=archive_response)

    snapshot = await connect_and_wait(api)

    assert snapshot["status"] == "failed"
    assert snapshot["error"] == error
    assert snapshot["ingested_at"] is None
    assert await file_count(sessions) == 0


@pytest.mark.parametrize(
    ("setting", "value", "error"),
    [
        ("ingest_max_tarball_bytes", 10, "archive is larger"),
        ("ingest_max_uncompressed_bytes", 100, "uncompressed"),
        ("ingest_max_files", 1, "more than 1 files"),
    ],
)
async def test_configured_limits_fail_the_snapshot(
    migrated_url: str, github: FakeGitHub, setting: str, value: int, error: str
) -> None:
    settings = make_settings(migrated_url).model_copy(update={setting: value})
    app = create_app(settings)
    async with client_for(app) as client:
        snapshot = await connect_and_wait(Api(client, app))

    assert snapshot["status"] == "failed"
    assert error in str(snapshot["error"])


async def test_a_crash_midway_removes_partial_files(
    api: Api, github: FakeGitHub, sessions: Sessions, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ingestion, "BATCH_MAX_FILES", 1)

    async def crash(*_: object) -> None:
        # by now every batch has been committed
        assert await file_count(sessions) == 2
        raise RuntimeError("secret internal detail")

    monkeypatch.setattr(ingestion.IngestionService, "_mark_ready", crash)

    snapshot = await connect_and_wait(api)

    assert snapshot["status"] == "failed"
    assert snapshot["error"] == "Unexpected error during ingestion."
    assert await file_count(sessions) == 0


async def test_connecting_a_failed_commit_retries_it(
    api: Api, github: FakeGitHub, sessions: Sessions
) -> None:
    github.tarball.mock(return_value=httpx.Response(404))
    failed = await connect_and_wait(api)
    github.tarball.mock(
        return_value=httpx.Response(200, content=tarball(member("a.txt", b"hello")))
    )

    retried = await connect_and_wait(api)

    assert retried["id"] == failed["id"]
    assert retried["status"] == "ready"
    assert retried["error"] is None
    assert retried["file_count"] == 1


async def test_stores_a_file_too_dense_to_index_in_full(
    api: Api, github: FakeGitHub, sessions: Sessions
) -> None:
    # indexed whole, this exceeds Postgres's 1 MB tsvector limit
    words = []
    for i in range(7800):
        digest = hashlib.sha256(str(i).encode()).hexdigest()
        words.append("-".join(digest[n : n + 16] for n in range(0, 64, 16)))
    content = " ".join(words)[:524_000]
    github.tarball.respond(content=tarball(member("dense.txt", content.encode())))

    snapshot = await connect_and_wait(api)

    assert snapshot["status"] == "ready"
    async with sessions() as session:
        assert await session.scalar(text("SELECT length(content) FROM snapshot_files")) == len(
            content
        )


async def test_stored_files_are_searchable(
    api: Api, github: FakeGitHub, sessions: Sessions
) -> None:
    await connect_and_wait(api)

    async with sessions() as session:
        full_text = await session.scalars(
            text(
                "SELECT path FROM snapshot_files "
                "WHERE search @@ plainto_tsquery('simple', 'verify_token')"
            )
        )
        substring = await session.scalars(
            text("SELECT path FROM snapshot_files WHERE content ILIKE '%ify_tok%'")
        )
        assert list(full_text) == ["src/auth.py"]
        assert list(substring) == ["src/auth.py"]


async def test_the_token_is_never_logged(
    migrated_url: str, github: FakeGitHub, caplog: pytest.LogCaptureFixture
) -> None:
    github.tarball.respond(401)
    settings = make_settings(migrated_url)
    settings = type(settings).model_validate(
        {"database_url": migrated_url, "github_token": "ghp_do_not_log"}
    )
    app = create_app(settings)
    caplog.set_level(logging.DEBUG)
    root = logging.getLogger()
    # configure_logging sets the level from settings, so lower it again after create_app
    root.setLevel(logging.DEBUG)

    async with client_for(app) as client:
        await connect_and_wait(Api(client, app))

    assert github.tarball.calls.last.request.headers["authorization"] == "Bearer ghp_do_not_log"
    assert "ingestion failed" in caplog.text
    for record in caplog.records:
        assert "ghp_do_not_log" not in str(vars(record))
