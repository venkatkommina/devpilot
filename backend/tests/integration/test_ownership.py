import asyncio
import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import pytest
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from devpilot.api.security import RateLimiter
from devpilot.db.models import Conversation, Message, Repository, User
from tests.integration.auth_support import (
    ALICE,
    BOB,
    CLIENT_SECRET,
    WRITE_HEADERS,
    FakeSignIn,
    cookie_for,
    fake_sign_in,
    sign_in_settings,
)
from tests.integration.factories import make_conversation, make_run, make_snapshot
from tests.integration.runs_support import HANG, RunsApi, runs_api

Sessions = async_sessionmaker[AsyncSession]


@pytest.fixture
def github() -> Iterator[FakeSignIn]:
    yield from fake_sign_in()


@dataclass
class Person:
    api: RunsApi
    headers: dict[str, str]
    github_id: int

    async def get(self, path: str) -> Any:
        return await self.api.client.get("/api/v1" + path, headers=self.headers)

    async def post(self, path: str, body: dict[str, Any] | None = None, **headers: str) -> Any:
        return await self.api.client.post(
            "/api/v1" + path, json=body, headers={**self.headers, **headers}
        )

    async def new_conversation(self) -> str:
        # the list is per user now, so a person doesn't see this repository before using it
        async with self.api.sessions() as session:
            repository_id = str(await session.scalar(select(Repository.id)))
        response = await self.post("/conversations", {"repository_id": repository_id})
        assert response.status_code == 201, response.text
        conversation_id: str = response.json()["id"]
        return conversation_id

    async def ask(self, conversation_id: str, **headers: str) -> Any:
        path = f"/conversations/{conversation_id}/messages"
        return await self.post(path, {"content": "Where are tokens verified?"}, **headers)


@asynccontextmanager
async def two_people(
    database_url: str,
    sessions: Sessions,
    github: FakeSignIn,
    script: list[Any] | None = None,
    **settings: Any,
) -> AsyncIterator[tuple[Person, Person]]:
    values = sign_in_settings(
        github_oauth_client_secret=SecretStr(CLIENT_SECRET), llm_provider="anthropic"
    )
    async with runs_api(database_url, sessions, script, **{**values, **settings}) as api:
        people = []
        for github_id, login in ((ALICE, "alice"), (BOB, "bob")):
            cookie = await cookie_for(api.client, github, (github_id, login))
            people.append(Person(api, {**WRITE_HEADERS, "Cookie": cookie}, github_id))
        yield people[0], people[1]


async def user_id(sessions: Sessions, github_id: int) -> uuid.UUID:
    async with sessions() as session:
        return (await session.scalars(select(User.id).where(User.github_id == github_id))).one()


async def spend(sessions: Sessions, tokens: int, owner: uuid.UUID | None) -> None:
    async with sessions.begin() as session:
        conversation = await make_conversation(session, await make_snapshot(session))
        # without one it stays with the local user, like anything made without sign-in
        if owner is not None:
            conversation.user_id = owner
        await make_run(
            session,
            conversation,
            "succeeded",
            input_tokens=tokens,
            output_tokens=0,
            created_at=datetime.now(UTC),
        )


async def test_one_user_cannot_see_or_touch_anothers_conversation(
    migrated_url: str, sessions: Sessions, github: FakeSignIn
) -> None:
    async with two_people(migrated_url, sessions, github) as (alice, bob):
        conversation = await alice.new_conversation()
        submitted = await alice.ask(conversation, **{"Idempotency-Key": "k"})
        run = submitted.json()["run"]["id"]
        await alice.api.manager.wait_until_idle()

        refused = [
            await bob.get(f"/conversations/{conversation}"),
            await bob.ask(conversation),
            await bob.ask(conversation, **{"Idempotency-Key": "k"}),
            await bob.get(f"/runs/{run}"),
            await bob.post(f"/runs/{run}/cancel"),
            await bob.get(f"/runs/{run}/events"),
        ]

        assert [response.status_code for response in refused] == [404] * 6
        assert {response.json()["type"] for response in refused} == {
            "/problems/conversation-not-found",
            "/problems/run-not-found",
        }
        for path in ("/conversations", "/conversations?limit=1"):
            assert (await bob.get(path)).json() == {"items": [], "next_cursor": None}

        mine = (await alice.get("/conversations")).json()["items"]
        assert [item["id"] for item in mine] == [conversation]
        assert len((await alice.get(f"/conversations/{conversation}")).json()["messages"]) == 2
        assert (await alice.get(f"/runs/{run}")).json()["status"] == "succeeded"
        assert "run.completed" in (await alice.get(f"/runs/{run}/events")).text
        # the public repository itself is shared, but only Alice's list has it
        assert len((await alice.get("/repositories")).json()["items"]) == 1
        assert (await bob.get("/repositories")).json()["items"] == []
        async with sessions() as session:
            assert len(list(await session.scalars(select(Message)))) == 2
            stored = await session.get_one(Conversation, uuid.UUID(conversation))
            assert stored.user_id == await user_id(sessions, ALICE)


async def test_conversations_made_without_sign_in_are_hidden_from_users(
    migrated_url: str, sessions: Sessions, github: FakeSignIn
) -> None:
    async with two_people(migrated_url, sessions, github) as (alice, _):
        local = alice.api.conversation_id

        assert (await alice.get(f"/conversations/{local}")).status_code == 404
        assert (await alice.ask(str(local))).status_code == 404
        assert (await alice.get("/conversations")).json()["items"] == []


async def test_without_sign_in_every_conversation_is_visible(
    migrated_url: str, sessions: Sessions
) -> None:
    async with runs_api(migrated_url, sessions) as api:
        async with sessions.begin() as session:
            owner = User(github_id=ALICE, login="alice")
            session.add(owner)
            await session.flush()
            (await session.get_one(Conversation, api.conversation_id)).user_id = owner.id

        response = await api.client.get(f"/api/v1/conversations/{api.conversation_id}")
        listed = await api.client.get("/api/v1/conversations")

        assert response.status_code == 200
        assert len(listed.json()["items"]) == 1


async def test_each_user_has_their_own_daily_budget(
    migrated_url: str, sessions: Sessions, github: FakeSignIn
) -> None:
    async with two_people(migrated_url, sessions, github, user_daily_token_budget=1000) as (
        alice,
        bob,
    ):
        mine, theirs = await alice.new_conversation(), await bob.new_conversation()
        await spend(sessions, 1000, await user_id(sessions, ALICE))

        spent = await alice.ask(mine)

        assert spent.status_code == 429
        assert spent.json()["type"] == "/problems/user-budget-exhausted"
        assert 0 < int(spent.headers["retry-after"]) <= 86400
        assert (await bob.ask(theirs)).status_code == 202
        await bob.api.manager.wait_until_idle()


async def test_the_global_budget_still_caps_everyone_together(
    migrated_url: str, sessions: Sessions, github: FakeSignIn
) -> None:
    async with two_people(
        migrated_url, sessions, github, daily_token_budget=1500, user_daily_token_budget=1000
    ) as (_, bob):
        theirs = await bob.new_conversation()
        await spend(sessions, 900, await user_id(sessions, ALICE))
        await spend(sessions, 600, None)

        response = await bob.ask(theirs)

        assert response.json()["type"] == "/problems/daily-budget-exhausted"


async def test_an_unlimited_user_is_not_held_to_either_daily_budget(
    migrated_url: str, sessions: Sessions, github: FakeSignIn
) -> None:
    async with two_people(
        migrated_url,
        sessions,
        github,
        daily_token_budget=1500,
        user_daily_token_budget=1000,
        unlimited_github_ids=str(ALICE),
    ) as (alice, bob):
        mine, theirs = await alice.new_conversation(), await bob.new_conversation()
        await spend(sessions, 5000, await user_id(sessions, ALICE))

        assert (await alice.ask(mine)).status_code == 202
        await alice.api.manager.wait_until_idle()
        # the total is over the global cap, and the others are still held to it
        refused = await bob.ask(theirs)
        assert refused.json()["type"] == "/problems/daily-budget-exhausted"


async def test_an_unlimited_user_still_has_the_active_run_cap(
    migrated_url: str, sessions: Sessions, github: FakeSignIn
) -> None:
    async with two_people(
        migrated_url,
        sessions,
        github,
        [HANG, HANG],
        max_active_runs_per_user=1,
        unlimited_github_ids=str(ALICE),
    ) as (alice, _):
        first, second = await alice.new_conversation(), await alice.new_conversation()

        started = await alice.ask(first)
        refused = await alice.ask(second)

        assert started.status_code == 202
        assert refused.json()["type"] == "/problems/too-many-active-runs"
        await alice.post(f"/runs/{started.json()['run']['id']}/cancel")


async def test_a_user_can_only_run_so_many_questions_at_once(
    migrated_url: str, sessions: Sessions, github: FakeSignIn
) -> None:
    async with two_people(
        migrated_url, sessions, github, [HANG, HANG, HANG], max_active_runs_per_user=2
    ) as (alice, bob):
        conversations = [await alice.new_conversation() for _ in range(5)]
        theirs = await bob.new_conversation()

        responses = await asyncio.gather(
            *(alice.ask(conversation, **{"Idempotency-Key": "k"}) for conversation in conversations)
        )

        codes = sorted(response.status_code for response in responses)
        assert codes == [202, 202, 429, 429, 429]
        refused = next(r for r in responses if r.status_code == 429)
        assert refused.json()["type"] == "/problems/too-many-active-runs"
        # asking again for a run that already started is not a new run
        accepted = conversations[[r.status_code for r in responses].index(202)]
        assert (await alice.ask(accepted, **{"Idempotency-Key": "k"})).status_code == 202
        assert (await bob.ask(theirs)).status_code == 202
        for response in (r for r in responses if r.status_code == 202):
            await alice.post(f"/runs/{response.json()['run']['id']}/cancel")


async def test_a_repeated_question_at_the_limit_gets_its_first_answer(
    migrated_url: str, sessions: Sessions, github: FakeSignIn
) -> None:
    async with two_people(migrated_url, sessions, github, [HANG], max_active_runs_per_user=1) as (
        alice,
        _,
    ):
        conversation = await alice.new_conversation()

        first, second = await asyncio.gather(
            alice.ask(conversation, **{"Idempotency-Key": "same"}),
            alice.ask(conversation, **{"Idempotency-Key": "same"}),
        )

        assert (first.status_code, second.status_code) == (202, 202)
        assert first.json()["run"]["id"] == second.json()["run"]["id"]
        await alice.post(f"/runs/{first.json()['run']['id']}/cancel")


async def test_the_rate_limit_follows_the_user_not_the_address(
    migrated_url: str, sessions: Sessions, github: FakeSignIn
) -> None:
    async with two_people(
        migrated_url,
        sessions,
        github,
        trusted_proxy_count=1,
    ) as (alice, bob):
        # set after signing in, which has a limit of its own from the same setting
        alice.api.app.state.rate_limiter = RateLimiter(2)
        for address in ("1.1.1.1", "2.2.2.2"):
            response = await alice.post(
                "/repositories", {"url": "x"}, **{"X-Forwarded-For": address}
            )
            assert response.status_code == 400

        limited = await alice.post("/repositories", {"url": "x"}, **{"X-Forwarded-For": "3.3.3.3"})
        shared_address = await bob.post(
            "/repositories", {"url": "x"}, **{"X-Forwarded-For": "1.1.1.1"}
        )

        assert limited.status_code == 429
        assert shared_address.status_code == 400
