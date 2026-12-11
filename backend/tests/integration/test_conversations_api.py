import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.integration.conftest import Api, FakeGitHub
from tests.integration.factories import (
    make_conversation,
    make_message,
    make_repository,
    make_run,
    make_snapshot,
)

Sessions = async_sessionmaker[AsyncSession]


async def test_create_a_conversation_after_ingestion(api: Api, github: FakeGitHub) -> None:
    connected = (await api.connect()).json()
    await api.wait_for_ingestion()

    response = await api.client.post(
        "/api/v1/conversations", json={"repository_id": connected["repository"]["id"]}
    )

    assert response.status_code == 201
    body = response.json()
    assert body["repository_id"] == connected["repository"]["id"]
    assert body["snapshot_id"] == connected["snapshot"]["id"]
    assert body["commit_sha"] == connected["snapshot"]["commit_sha"]
    assert body["title"] is None

    detail = (await api.client.get(f"/api/v1/conversations/{body['id']}")).json()
    assert detail == body | {"messages": [], "latest_run": None}


async def test_pins_the_most_recently_ingested_ready_snapshot(api: Api, sessions: Sessions) -> None:
    now = datetime.now(UTC)
    async with sessions.begin() as session:
        repository = await make_repository(session)
        common = {"repository_id": repository.id}
        await make_snapshot(session, **common, status="ready", ingested_at=now - timedelta(days=1))
        latest_ready = await make_snapshot(session, **common, status="ready", ingested_at=now)
        await make_snapshot(session, **common, status="failed")
        await make_snapshot(session, **common, status="ingesting")

    # the sweeper only runs at startup, so the ingesting row is left alone here
    response = await api.client.post(
        "/api/v1/conversations", json={"repository_id": str(repository.id)}
    )

    assert response.json()["snapshot_id"] == str(latest_ready.id)


async def test_conflict_without_a_ready_snapshot(api: Api, sessions: Sessions) -> None:
    async with sessions.begin() as session:
        snapshot = await make_snapshot(session, status="failed")

    response = await api.client.post(
        "/api/v1/conversations", json={"repository_id": str(snapshot.repository_id)}
    )

    assert response.status_code == 409
    assert response.json()["type"] == "/problems/no-ready-snapshot"


async def test_unknown_repository_or_conversation_is_404(api: Api) -> None:
    created = await api.client.post(
        "/api/v1/conversations", json={"repository_id": str(uuid.uuid4())}
    )
    fetched = await api.client.get(f"/api/v1/conversations/{uuid.uuid4()}")

    assert created.status_code == 404
    assert fetched.status_code == 404
    assert fetched.json()["type"] == "/problems/conversation-not-found"


async def test_lists_newest_first_with_a_repository_filter_and_cursor(
    api: Api, sessions: Sessions
) -> None:
    ids = []
    async with sessions.begin() as session:
        mine = await make_snapshot(session, status="ready")
        other = await make_snapshot(session, status="ready")
    for _ in range(3):
        async with sessions.begin() as session:
            ids.append(str((await make_conversation(session, mine)).id))
    async with sessions.begin() as session:
        await make_conversation(session, other)

    url = f"/api/v1/conversations?repository_id={mine.repository_id}&limit=2"
    first = (await api.client.get(url)).json()
    second = (await api.client.get(f"{url}&cursor={first['next_cursor']}")).json()
    everything = (await api.client.get("/api/v1/conversations")).json()

    assert [c["id"] for c in first["items"] + second["items"]] == ids[::-1]
    assert second["next_cursor"] is None
    assert first["items"][0]["commit_sha"] == mine.commit_sha
    assert len(everything["items"]) == 4


async def test_returns_messages_in_order(api: Api, sessions: Sessions) -> None:
    citation = {"path": "a.py", "start_line": 1, "end_line": 2, "verified": True}
    async with sessions.begin() as session:
        conversation = await make_conversation(session, await make_snapshot(session))
    async with sessions.begin() as session:
        run = await make_run(session, conversation, "succeeded")
    async with sessions.begin() as session:
        await make_message(
            session,
            conversation,
            role="assistant",
            content="In a.py.",
            run_id=run.id,
            citations=[citation],
        )

    body = (await api.client.get(f"/api/v1/conversations/{conversation.id}")).json()

    question, answer = body["messages"]
    assert question["role"] == "user"
    assert question["run_id"] is None
    assert question["citations"] is None
    assert answer["content"] == "In a.py."
    assert answer["run_id"] == str(run.id)
    assert answer["citations"] == [citation]


async def test_reports_the_latest_run_so_a_client_can_reattach(
    api: Api, sessions: Sessions
) -> None:
    async with sessions.begin() as session:
        conversation = await make_conversation(session, await make_snapshot(session))
    url = f"/api/v1/conversations/{conversation.id}"
    assert (await api.client.get(url)).json()["latest_run"] is None

    async with sessions.begin() as session:
        await make_run(
            session, conversation, "failed", error_code="llm_error", error_message="boom"
        )
    failed = (await api.client.get(url)).json()["latest_run"]
    assert (failed["status"], failed["error_code"], failed["error_message"]) == (
        "failed",
        "llm_error",
        "boom",
    )

    async with sessions.begin() as session:
        running = await make_run(session, conversation, "running")
    latest = (await api.client.get(url)).json()["latest_run"]
    assert latest == {
        "id": str(running.id),
        "status": "running",
        "error_code": None,
        "error_message": None,
    }
