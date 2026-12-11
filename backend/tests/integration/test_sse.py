import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

import httpx
import uvicorn
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from devpilot.api.sse import HEARTBEAT, stream_run_events
from devpilot.db.models import RunStatus
from devpilot.services.run_log import RunLog, RunNotifier
from tests.fakes import plan, say
from tests.integration.factories import make_conversation, make_run, make_snapshot
from tests.integration.runs_support import HANG, runs_api

Sessions = async_sessionmaker[AsyncSession]


@dataclass
class Frame:
    id: int
    event: str
    data: dict[str, Any]


def parse(body: str) -> list[Frame]:
    frames = []
    for block in body.split("\n\n"):
        if not block or block.startswith(":"):
            continue
        fields = dict(line.split(": ", 1) for line in block.split("\n"))
        frames.append(Frame(int(fields["id"]), fields["event"], json.loads(fields["data"])))
    return frames


# httpx's ASGI transport waits for the whole response, so live behaviour needs a real server
@asynccontextmanager
async def serving(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    config = uvicorn.Config(
        app, host="127.0.0.1", port=0, lifespan="off", ws="none", log_config=None
    )
    server = uvicorn.Server(config)
    task = asyncio.create_task(server.serve())
    try:
        async with asyncio.timeout(10):
            while not server.started:  # noqa: ASYNC110
                await asyncio.sleep(0.01)
        port = server.servers[0].sockets[0].getsockname()[1]
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=10) as client:
            yield client
    finally:
        server.should_exit = True
        await task


async def read_until(response: httpx.Response, marker: str) -> str:
    received = ""
    async for chunk in response.aiter_text():
        received += chunk
        if marker in received and received.endswith("\n\n"):
            break
    return received


async def test_replays_a_finished_run_and_closes(migrated_url: str, sessions: Sessions) -> None:
    async with runs_api(migrated_url, sessions) as api:
        run_id = await api.start_run()
        await api.manager.wait_until_idle()

        response = await api.client.get(f"/api/v1/runs/{run_id}/events")

        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        frames = parse(response.text)
        stored = await api.events(run_id)
        assert [(f.id, f.event, f.data) for f in frames] == [
            (e.id, e.type, e.payload) for e in stored
        ]
        assert frames[-1].event == "run.completed"


async def test_resumes_after_the_last_event_the_client_saw(
    migrated_url: str, sessions: Sessions
) -> None:
    async with runs_api(migrated_url, sessions) as api:
        run_id = await api.start_run()
        await api.manager.wait_until_idle()
        ids = [event.id for event in await api.events(run_id)]
        url = f"/api/v1/runs/{run_id}/events"

        by_header = await api.client.get(url, headers={"Last-Event-ID": str(ids[2])})
        by_query = await api.client.get(url, params={"after": ids[2]})
        both = await api.client.get(
            url, params={"after": 0}, headers={"Last-Event-ID": str(ids[-2])}
        )
        nothing_left = await api.client.get(url, headers={"Last-Event-ID": str(ids[-1])})

        assert [f.id for f in parse(by_header.text)] == ids[3:]
        assert by_query.text == by_header.text
        assert [f.id for f in parse(both.text)] == ids[-1:]
        assert nothing_left.status_code == 200
        assert nothing_left.text == ""


async def test_rejects_unknown_runs_and_bad_ids(migrated_url: str, sessions: Sessions) -> None:
    async with runs_api(migrated_url, sessions) as api:
        url = f"/api/v1/runs/{uuid.uuid4()}/events"

        assert (await api.client.get(url)).status_code == 404
        assert (await api.client.get(url, headers={"Last-Event-ID": "abc"})).status_code == 422


async def test_disconnecting_does_not_stop_the_run_and_reconnecting_resumes(
    migrated_url: str, sessions: Sessions
) -> None:
    release = asyncio.Event()
    script = [plan(), release, say("Done."), say("The answer.")]
    async with runs_api(migrated_url, sessions, script) as api, serving(api.app) as http:
        run_id = await api.start_run()
        url = f"/api/v1/runs/{run_id}/events"

        async with http.stream("GET", url) as response:
            first = parse(await read_until(response, "plan.created"))
        assert (await api.run(run_id))["status"] == "running"

        last_seen = str(first[-1].id)
        async with http.stream("GET", url, headers={"Last-Event-ID": last_seen}) as response:
            release.set()
            rest = parse(await read_until(response, "run.completed"))

        assert [f.id for f in first + rest] == [e.id for e in await api.events(run_id)]
        assert (await api.run(run_id))["status"] == "succeeded"


async def test_sends_a_heartbeat_while_nothing_happens(
    migrated_url: str, sessions: Sessions
) -> None:
    async with (
        runs_api(migrated_url, sessions, [HANG], sse_heartbeat_seconds=0.05) as api,
        serving(api.app) as http,
    ):
        run_id = await api.start_run()

        async with http.stream("GET", f"/api/v1/runs/{run_id}/events") as response:
            received = await read_until(response, HEARTBEAT)

        assert HEARTBEAT in received
        await api.client.post(f"/api/v1/runs/{run_id}/cancel")


async def test_events_written_while_streaming_arrive_exactly_once(sessions: Sessions) -> None:
    async with sessions.begin() as session:
        conversation = await make_conversation(session, await make_snapshot(session))
        run = await make_run(session, conversation, "running")
    notifier = RunNotifier()
    log = RunLog(sessions, notifier, run.id)

    async def write() -> None:
        # in parallel, like concurrent tool calls
        for batch in range(15):
            await asyncio.gather(
                *(log.emit("answer.delta", {"text": str(batch)}) for _ in range(4))
            )
        await log.fail(RunStatus.FAILED, "x", "x")

    async def read() -> list[Frame]:
        # a long heartbeat, so a missed wake-up would hang the test
        stream = stream_run_events(sessions, notifier, run.id, 0, heartbeat_seconds=30)
        return parse("".join([chunk async for chunk in stream]))

    async with asyncio.timeout(20):
        frames, _ = await asyncio.gather(read(), write())

    ids = [frame.id for frame in frames]
    assert len(ids) == 61
    assert ids == sorted(set(ids))
    assert frames[-1].event == "run.failed"
