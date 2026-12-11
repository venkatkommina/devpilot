import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

import httpx
import httpx2
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from devpilot.agent.mcp_client import connect
from devpilot.api.app import create_app
from devpilot.db.models import RunEvent
from devpilot.github.client import GitHubClient
from devpilot.services.run_manager import RunManager, ToolConnector
from tests.conftest import client_for, make_settings
from tests.fakes import FakeModel, calls, plan, say
from tests.integration.factories import make_conversation
from tests.integration.mcp_support import TOKEN, URL, McpServer, add_snapshot

AUTH = "import jwt\n\n\ndef verify_token(token):\n    return jwt.decode(token)\n"
ANSWER = "Tokens are verified by `verify_token` [src/auth.py:4-5]."
HANG = 60.0


def answering_script() -> list[Any]:
    return [plan(), calls(("read_file", {"path": "src/auth.py"})), say("Done."), say(ANSWER)]


@dataclass
class RunsApi:
    client: httpx.AsyncClient
    app: FastAPI
    model: FakeModel
    sessions: async_sessionmaker[AsyncSession]
    conversation_id: uuid.UUID

    @property
    def manager(self) -> RunManager:
        manager: RunManager = self.app.state.runs
        return manager

    async def submit(
        self,
        content: str = "Where are tokens verified?",
        *,
        key: str | None = None,
        conversation_id: uuid.UUID | None = None,
        **kwargs: Any,
    ) -> httpx.Response:
        headers = kwargs.pop("headers", {})
        if key:
            headers["Idempotency-Key"] = key
        return await self.client.post(
            f"/api/v1/conversations/{conversation_id or self.conversation_id}/messages",
            json={"content": content},
            headers=headers,
            **kwargs,
        )

    async def start_run(self, content: str = "Where are tokens verified?") -> str:
        response = await self.submit(content)
        assert response.status_code == 202, response.text
        run_id: str = response.json()["run"]["id"]
        return run_id

    async def finished_run(self, run_id: str) -> dict[str, Any]:
        await self.manager.wait_until_idle()
        return await self.run(run_id)

    async def run(self, run_id: str) -> dict[str, Any]:
        response = await self.client.get(f"/api/v1/runs/{run_id}")
        assert response.status_code == 200, response.text
        body: dict[str, Any] = response.json()
        return body

    async def events(self, run_id: str) -> list[RunEvent]:
        async with self.sessions() as session:
            return list(
                await session.scalars(
                    select(RunEvent)
                    .where(RunEvent.run_id == uuid.UUID(run_id))
                    .order_by(RunEvent.id)
                )
            )


@asynccontextmanager
async def runs_api(
    database_url: str,
    sessions: async_sessionmaker[AsyncSession],
    script: list[Any] | None = None,
    *,
    connect_tools: ToolConnector | None = None,
    **settings: Any,
) -> AsyncIterator[RunsApi]:
    snapshot = await add_snapshot(sessions, {"src/auth.py": AUTH})
    async with sessions.begin() as session:
        conversation = await make_conversation(session, snapshot)
    github = GitHubClient(None)
    mcp_app = McpServer(sessions, github).app()
    transport = httpx2.ASGITransport(app=mcp_app)
    model = FakeModel(script=answering_script() if script is None else script)
    defaults = {"llm_model": "fake-model", "anthropic_api_key": SecretStr("test-llm-key")}
    app = create_app(
        make_settings(database_url).model_copy(update=defaults | settings),
        create_model=lambda: model,
        connect_tools=connect_tools
        or (lambda context: connect(URL, TOKEN, context, transport=transport)),
    )
    try:
        async with mcp_app.router.lifespan_context(mcp_app), client_for(app) as client:
            yield RunsApi(client, app, model, sessions, conversation.id)
    finally:
        await github.aclose()
