import asyncio
import uuid
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from typing import Any

import pytest
from langchain_core.exceptions import ModelAuthenticationError, ModelRateLimitError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from devpilot.agent.context import ToolClient
from devpilot.agent.mcp_client import McpUnavailableError, RepositoryContext
from devpilot.db.models import AgentRun, Message, ToolCall
from devpilot.services.sweeper import sweep_orphaned_work
from tests.fakes import calls, plan, say
from tests.integration.factories import make_conversation, make_run, make_snapshot
from tests.integration.runs_support import ANSWER, HANG, RunsApi, answering_script, runs_api

Sessions = async_sessionmaker[AsyncSession]


async def count(sessions: Sessions, model: type[AgentRun] | type[Message]) -> int:
    async with sessions() as session:
        return await session.scalar(select(func.count()).select_from(model)) or 0


async def wait_for_event(api: RunsApi, run_id: str, type_: str) -> None:
    async with asyncio.timeout(10):
        while type_ not in [event.type for event in await api.events(run_id)]:  # noqa: ASYNC110
            await asyncio.sleep(0.02)


async def test_a_question_is_answered_in_the_background(
    migrated_url: str, sessions: Sessions
) -> None:
    async with runs_api(migrated_url, sessions) as api:
        response = await api.submit()

        assert response.status_code == 202
        body = response.json()
        assert body["message"]["role"] == "user"
        assert body["run"]["status"] == "queued"

        run = await api.finished_run(body["run"]["id"])

        assert run["status"] == "succeeded"
        assert (run["provider"], run["model"]) == ("anthropic", "fake-model")
        assert (run["input_tokens"], run["output_tokens"]) == (400, 40)
        assert run["tool_call_count"] == 1
        assert [(c["tool_name"], c["status"]) for c in run["tool_calls"]] == [
            ("read_file", "succeeded")
        ]
        assert run["started_at"] and run["finished_at"]
        assert run["error_code"] is None

        conversation = (await api.client.get(f"/api/v1/conversations/{api.conversation_id}")).json()
        assert conversation["title"] == "Where are tokens verified?"
        question, answer = conversation["messages"]
        assert question["content"] == "Where are tokens verified?"
        assert answer["content"] == ANSWER
        assert answer["run_id"] == run["id"]
        assert [c["verified"] for c in answer["citations"]] == [True]

        events = await api.events(run["id"])
        assert [event.type for event in events] == [
            "run.started",
            "plan.created",
            "tool.started",
            "tool.completed",
            "answer.delta",
            "answer.completed",
            "run.completed",
        ]
        assert all(event.payload["run_id"] == run["id"] for event in events)
        assert events[-2].payload["message_id"] == answer["id"]
        assert events[-1].payload["tool_call_count"] == 1


async def test_a_follow_up_question_includes_the_earlier_answer(
    migrated_url: str, sessions: Sessions
) -> None:
    script = [*answering_script(), plan(), say("Done."), say("As before.")]
    async with runs_api(migrated_url, sessions, script) as api:
        await api.finished_run(await api.start_run("First?"))
        await api.finished_run(await api.start_run("Second?"))

        contents = [str(message.content) for message in api.model.requests[-1]]
        assert "First?" in contents
        assert ANSWER in contents


async def test_the_same_idempotency_key_returns_the_original_run(
    migrated_url: str, sessions: Sessions
) -> None:
    async with runs_api(migrated_url, sessions) as api:
        first = (await api.submit(key="abc")).json()
        await api.manager.wait_until_idle()
        again = await api.submit(key="abc")

        assert again.status_code == 202
        assert again.json()["message"] == first["message"]
        assert again.json()["run"] == {"id": first["run"]["id"], "status": "succeeded"}
        assert await count(sessions, AgentRun) == 1


async def test_simultaneous_duplicates_create_one_run(
    migrated_url: str, sessions: Sessions
) -> None:
    async with runs_api(migrated_url, sessions, [HANG]) as api:
        responses = await asyncio.gather(*(api.submit(key="abc") for _ in range(5)))

        assert [r.status_code for r in responses] == [202] * 5
        assert len({r.json()["run"]["id"] for r in responses}) == 1
        assert await count(sessions, AgentRun) == 1
        assert await count(sessions, Message) == 1


async def test_a_second_run_is_rejected_while_one_is_active(
    migrated_url: str, sessions: Sessions
) -> None:
    async with runs_api(migrated_url, sessions, [HANG]) as api:
        await api.start_run()

        response = await api.submit("Another?")

        assert response.status_code == 409
        assert response.json()["type"] == "/problems/run-already-active"
        assert await count(sessions, Message) == 1


async def test_cancelling_a_run(migrated_url: str, sessions: Sessions) -> None:
    async with runs_api(migrated_url, sessions, [plan(), HANG]) as api:
        run_id = await api.start_run()
        await wait_for_event(api, run_id, "plan.created")

        response = await api.client.post(f"/api/v1/runs/{run_id}/cancel")

        assert response.status_code == 202
        assert response.json()["status"] == "cancelled"
        async with asyncio.timeout(5):
            await api.manager.wait_until_idle()
        events = await api.events(run_id)
        assert events[-1].type == "run.failed"
        assert events[-1].payload["status"] == "cancelled"
        again = await api.client.post(f"/api/v1/runs/{run_id}/cancel")
        assert again.status_code == 409
        assert again.json()["type"] == "/problems/run-already-finished"
        api.model.script[:] = answering_script()
        assert (await api.finished_run(await api.start_run()))["status"] == "succeeded"


async def test_cancelling_before_the_task_has_started(
    migrated_url: str, sessions: Sessions
) -> None:
    async with runs_api(migrated_url, sessions, [HANG]) as api:
        run_id = await api.start_run()

        assert await api.manager.cancel(uuid.UUID(run_id))

        assert (await api.finished_run(run_id))["status"] == "cancelled"
        assert [e.type for e in await api.events(run_id)][-1] == "run.failed"


class HangingTools:
    async def list_tools(self) -> list[dict[str, Any]]:
        return []

    async def call_tool(self, name: str, arguments: Mapping[str, Any]) -> dict[str, Any]:
        await asyncio.sleep(HANG)
        return {}


@asynccontextmanager
async def hanging_tools(context: RepositoryContext) -> AsyncIterator[ToolClient]:
    yield HangingTools()


async def test_cancelling_during_a_tool_call_closes_the_tool_call(
    migrated_url: str, sessions: Sessions
) -> None:
    script = [plan(), calls(("read_file", {"path": "a"}))]
    async with runs_api(migrated_url, sessions, script, connect_tools=hanging_tools) as api:
        run_id = await api.start_run()
        await wait_for_event(api, run_id, "tool.started")

        await api.client.post(f"/api/v1/runs/{run_id}/cancel")
        run = await api.finished_run(run_id)

        assert [c["status"] for c in run["tool_calls"]] == ["failed"]


async def test_a_run_that_takes_too_long_times_out(migrated_url: str, sessions: Sessions) -> None:
    async with runs_api(
        migrated_url, sessions, [plan(), HANG], agent_run_timeout_seconds=1.0
    ) as api:
        run = await api.finished_run(await api.start_run())

        assert run["status"] == "timed_out"
        assert run["error_code"] == "timeout"
        assert run["input_tokens"] == 100
        assert (await api.events(run["id"]))[-1].payload["status"] == "timed_out"


@pytest.mark.parametrize(
    ("script", "error_code"),
    [
        ([ModelAuthenticationError()], "llm_auth_error"),
        ([plan(), ModelRateLimitError(), ModelRateLimitError(), ModelRateLimitError()], None),
    ],
)
async def test_a_model_failure_fails_the_run(
    migrated_url: str,
    sessions: Sessions,
    script: list[Any],
    error_code: str | None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("devpilot.agent.llm.asyncio.sleep", _no_wait)
    async with runs_api(migrated_url, sessions, script) as api:
        run = await api.finished_run(await api.start_run())

        assert run["status"] == "failed"
        assert run["error_code"] == (error_code or "llm_rate_limited")
        assert api.model.script == []


async def _no_wait(seconds: float) -> None:
    return None


@pytest.mark.parametrize(
    ("error", "error_code"),
    [(McpUnavailableError(), "mcp_unavailable"), (RuntimeError("secret"), "internal_error")],
)
async def test_a_run_that_cannot_use_its_tools_fails(
    migrated_url: str, sessions: Sessions, error: Exception, error_code: str
) -> None:
    @asynccontextmanager
    async def broken(context: RepositoryContext) -> AsyncIterator[ToolClient]:
        raise error
        yield

    async with runs_api(migrated_url, sessions, connect_tools=broken) as api:
        run = await api.finished_run(await api.start_run())

        assert run["status"] == "failed"
        assert run["error_code"] == error_code
        assert "secret" not in run["error_message"]


async def test_shutting_down_fails_active_runs(migrated_url: str, sessions: Sessions) -> None:
    async with runs_api(migrated_url, sessions, [HANG]) as api:
        run_id = await api.start_run()
        await wait_for_event(api, run_id, "run.started")

    async with sessions() as session:
        run = await session.get_one(AgentRun, uuid.UUID(run_id))
    assert (run.status, run.error_code) == ("failed", "interrupted")


async def test_the_sweeper_finishes_orphaned_runs(sessions: Sessions) -> None:
    async with sessions.begin() as session:
        conversation = await make_conversation(session, await make_snapshot(session))
        run = await make_run(session, conversation, "running")
        session.add(ToolCall(run_id=run.id, tool_name="read_file", arguments={}))

    await sweep_orphaned_work(sessions)

    async with sessions() as session:
        swept = await session.get_one(AgentRun, run.id)
        tool_call = await session.scalar(select(ToolCall))
    assert (swept.status, swept.error_code) == ("failed", "orphaned")
    assert tool_call is not None
    assert tool_call.status == "failed"


async def test_nul_characters_from_the_model_do_not_break_the_run(
    migrated_url: str, sessions: Sessions
) -> None:
    script = [plan(), calls(("read_file", {"path": "a\x00b"})), say("Done."), say("No\x00thing.")]
    async with runs_api(migrated_url, sessions, script) as api:
        run = await api.finished_run(await api.start_run())

        assert run["status"] == "succeeded"
        assert run["tool_calls"][0]["status"] == "failed"


@pytest.mark.parametrize("content", ["", "   ", "a" * 4001, "a\x00b"])
async def test_rejects_bad_content(migrated_url: str, sessions: Sessions, content: str) -> None:
    async with runs_api(migrated_url, sessions) as api:
        assert (await api.submit(content)).status_code == 422


async def test_unknown_ids_are_not_found(migrated_url: str, sessions: Sessions) -> None:
    async with runs_api(migrated_url, sessions) as api:
        missing = uuid.uuid4()

        assert (await api.submit(conversation_id=missing)).status_code == 404
        assert (await api.client.get(f"/api/v1/runs/{missing}")).status_code == 404
        assert (await api.client.post(f"/api/v1/runs/{missing}/cancel")).status_code == 404


async def test_submitting_without_a_model_is_refused(migrated_url: str, sessions: Sessions) -> None:
    async with runs_api(migrated_url, sessions, llm_model="") as api:
        response = await api.submit()

        assert response.status_code == 503
        assert response.json()["type"] == "/problems/llm-not-configured"
        assert await count(sessions, Message) == 0
