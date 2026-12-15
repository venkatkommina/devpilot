"""Each user's repository list, plus what several different people connected lately (ADR-036)."""

import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

import httpx
import pytest
import respx
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from devpilot.db.models import Repository, RepositoryConnection, User
from devpilot.services import repositories
from devpilot.services.auth import local_user_id
from tests.integration.auth_support import (
    WRITE_HEADERS,
    FakeSignIn,
    cookie_for,
    sign_in_api,
)
from tests.integration.conftest import FakeGitHub
from tests.integration.factories import make_repository

Sessions = async_sessionmaker[AsyncSession]


async def add_user(session: AsyncSession, github_id: int) -> uuid.UUID:
    user = User(github_id=github_id, login=f"user{github_id}")
    session.add(user)
    await session.flush()
    return user.id


async def connect(
    session: AsyncSession,
    user_id: uuid.UUID,
    repository: Repository,
    *,
    days_ago: float = 0,
    hours_ago: float = 0,
) -> None:
    session.add(
        RepositoryConnection(
            user_id=user_id,
            repository_id=repository.id,
            last_connected_at=func.now() - timedelta(days=days_ago, hours=hours_ago),
        )
    )
    await session.flush()


async def names(session: AsyncSession, user_id: uuid.UUID) -> list[tuple[str, int]]:
    return [
        (entry.repository.name, entry.user_count)
        for entry in await repositories.trending_repositories(session, user_id)
    ]


async def listed(session: AsyncSession, user_id: uuid.UUID | None, **kwargs: Any) -> list[str]:
    result = await repositories.list_repositories(
        session, owner_id=user_id, limit=kwargs.pop("limit", 20), cursor=kwargs.pop("cursor", None)
    )
    return [repository.name for repository in result.page.items]


# ranking, straight against the database


async def test_a_user_sees_their_own_repositories_newest_first(sessions: Sessions) -> None:
    async with sessions.begin() as session:
        me = await add_user(session, 1)
        old = await make_repository(session, name="old")
        new = await make_repository(session, name="new")
        await make_repository(session, name="not-mine")
        await connect(session, me, old, days_ago=40)  # "yours" has no time limit
        await connect(session, me, new, days_ago=1)

        assert await listed(session, me) == ["new", "old"]


async def test_your_list_pages_and_only_the_first_page_has_trending(sessions: Sessions) -> None:
    async with sessions.begin() as session:
        me = await add_user(session, 1)
        for index in range(3):
            await connect(
                session, me, await make_repository(session, name=f"r{index}"), hours_ago=index
            )

        first = await repositories.list_repositories(session, owner_id=me, limit=2, cursor=None)
        second = await repositories.list_repositories(
            session, owner_id=me, limit=2, cursor=first.page.next_cursor
        )

        assert [r.name for r in first.page.items] == ["r0", "r1"]
        assert [r.name for r in second.page.items] == ["r2"]
        assert second.page.next_cursor is None
        assert second.trending == []


async def test_one_strangers_repository_is_not_shown(sessions: Sessions) -> None:
    async with sessions.begin() as session:
        me, stranger = await add_user(session, 1), await add_user(session, 2)
        await connect(session, stranger, await make_repository(session, name="secret"))

        assert await names(session, me) == []
        assert await listed(session, me) == []


async def test_a_repository_shows_once_two_different_users_connected_it(
    sessions: Sessions,
) -> None:
    async with sessions.begin() as session:
        me, one, two = [await add_user(session, n) for n in (1, 2, 3)]
        shared = await make_repository(session, name="shared")
        await connect(session, one, shared)
        assert await names(session, me) == []
        await connect(session, two, shared)

        assert await names(session, me) == [("shared", 2)]
        # not in "yours" until I use it
        assert await listed(session, me) == []


async def test_a_users_own_repositories_are_not_repeated_in_trending(sessions: Sessions) -> None:
    async with sessions.begin() as session:
        me, one, two = [await add_user(session, n) for n in (1, 2, 3)]
        shared = await make_repository(session, name="shared")
        for user in (me, one, two):
            await connect(session, user, shared)

        assert await names(session, me) == []
        assert await listed(session, me) == ["shared"]


async def test_the_stand_in_user_without_sign_in_is_not_a_person(sessions: Sessions) -> None:
    async with sessions.begin() as session:
        me, one = await add_user(session, 1), await add_user(session, 2)
        shared = await make_repository(session, name="shared")
        await connect(session, await local_user_id(session), shared)
        await connect(session, one, shared)

        assert await names(session, me) == []


async def test_trending_keeps_five_ranked_by_users_then_by_recency(sessions: Sessions) -> None:
    async with sessions.begin() as session:
        me = await add_user(session, 1)
        people = [await add_user(session, n) for n in range(10, 20)]
        # name: how many people, and how many hours ago the latest of them connected
        shapes = {
            "a": (6, 5),
            "b": (4, 9),
            "c": (4, 2),
            "d": (3, 1),
            "e": (2, 8),
            "f": (2, 3),
            "g": (2, 30),
        }
        for name, (count, hours) in shapes.items():
            repository = await make_repository(session, name=name)
            for person in people[:count]:
                await connect(session, person, repository, hours_ago=hours)

        # g is the sixth and drops; c beats b and f beats e on the later connection
        assert await names(session, me) == [("a", 6), ("c", 4), ("b", 4), ("d", 3), ("f", 2)]


async def test_trending_only_counts_the_last_thirty_days(sessions: Sessions) -> None:
    async with sessions.begin() as session:
        me, one, two = [await add_user(session, n) for n in (1, 2, 3)]
        recent = await make_repository(session, name="recent")
        stale = await make_repository(session, name="stale")
        half = await make_repository(session, name="half")
        edge = await make_repository(session, name="edge")
        for person in (one, two):
            await connect(session, person, recent, days_ago=29)
            await connect(session, person, stale, days_ago=31)
        await connect(session, one, half, days_ago=1)
        await connect(session, two, half, days_ago=45)  # one of two is too old: only one counts
        await connect(session, one, edge, days_ago=29, hours_ago=23)
        await connect(session, two, edge, days_ago=30, hours_ago=1)

        assert await names(session, me) == [("recent", 2)]


async def test_recording_a_connection_twice_keeps_one_row_and_refreshes_the_time(
    sessions: Sessions,
) -> None:
    async with sessions.begin() as session:
        me = await add_user(session, 1)
        repository = await make_repository(session, name="again")
        await connect(session, me, repository, days_ago=40)
        long_ago = await session.scalar(select(RepositoryConnection.last_connected_at))

        await repositories.record_connection(session, me, repository.id)
        await repositories.record_connection(session, me, repository.id)

        rows = list(await session.scalars(select(RepositoryConnection)))
        assert len(rows) == 1
        assert long_ago is not None
        assert rows[0].last_connected_at - long_ago > timedelta(days=39)


async def test_without_sign_in_every_repository_is_listed_and_none_trends(
    sessions: Sessions,
) -> None:
    async with sessions.begin() as session:
        await make_repository(session, name="one")
        await make_repository(session, name="two")

        result = await repositories.list_repositories(session, owner_id=None, limit=20, cursor=None)

        assert sorted(r.name for r in result.page.items) == ["one", "two"]
        assert result.trending == []


# through the API, with three people signed in


@pytest.fixture
def github_world() -> Iterator[tuple[FakeGitHub, FakeSignIn]]:
    with respx.mock(assert_all_called=False) as router:
        yield FakeGitHub(router), FakeSignIn(router)


@dataclass
class Person:
    client: httpx.AsyncClient
    headers: dict[str, str]

    async def get(self, path: str) -> httpx.Response:
        return await self.client.get("/api/v1" + path, headers=self.headers)

    async def post(self, path: str, body: dict[str, Any]) -> httpx.Response:
        return await self.client.post("/api/v1" + path, json=body, headers=self.headers)

    async def connect(self) -> httpx.Response:
        return await self.post("/repositories", {"url": "https://github.com/Octo/Demo"})

    async def listing(self) -> dict[str, Any]:
        response = await self.get("/repositories")
        assert response.status_code == 200, response.text
        body: dict[str, Any] = response.json()
        return body


@asynccontextmanager
async def three_people(
    database_url: str, world: tuple[FakeGitHub, FakeSignIn]
) -> AsyncIterator[tuple[Person, Person, Person, Any]]:
    _, sign_in = world
    async with sign_in_api(database_url, allow_any_github_user=True) as (client, app):
        people = []
        for github_id in (101, 202, 303):
            cookie = await cookie_for(client, sign_in, (github_id, f"user{github_id}"))
            people.append(Person(client, {**WRITE_HEADERS, "Cookie": cookie}))
        yield people[0], people[1], people[2], app


async def test_connecting_puts_a_repository_in_your_list_and_shows_it_to_no_one_else(
    migrated_url: str, github_world: tuple[FakeGitHub, FakeSignIn]
) -> None:
    async with three_people(migrated_url, github_world) as (alice, bob, _, app):
        connected = await alice.connect()
        await app.state.ingestion.wait_until_idle()

        mine = await alice.listing()
        assert [r["id"] for r in mine["items"]] == [connected.json()["repository"]["id"]]
        assert mine["trending"] == []
        assert await bob.listing() == {"items": [], "next_cursor": None, "trending": []}
        # the repository itself and its snapshot stay readable by id, conversations need that
        repository_id = connected.json()["repository"]["id"]
        assert (await bob.get(f"/repositories/{repository_id}")).status_code == 200
        snapshot_id = connected.json()["snapshot"]["id"]
        assert (await bob.get(f"/snapshots/{snapshot_id}")).status_code == 200


async def test_two_people_make_a_repository_trend_for_a_third_without_saying_who(
    migrated_url: str, github_world: tuple[FakeGitHub, FakeSignIn]
) -> None:
    async with three_people(migrated_url, github_world) as (alice, bob, carol, app):
        await alice.connect()
        await app.state.ingestion.wait_until_idle()
        assert (await carol.listing())["trending"] == []

        again = await bob.connect()
        assert again.status_code == 200  # already ingested, and still recorded for Bob

        response = await carol.get("/repositories")
        body = response.json()
        assert body["items"] == []
        assert len(body["trending"]) == 1
        entry = body["trending"][0]
        assert entry["user_count"] == 2
        assert (entry["owner"], entry["name"]) == ("octo", "demo")
        assert set(entry) == {
            "id",
            "owner",
            "name",
            "default_branch",
            "description",
            "html_url",
            "user_count",
        }
        for private in ("user101", "user202", "101", "202", "alice", "bob"):
            assert private not in response.text
        # for the two who connected it, it is theirs and not trending
        assert (await alice.listing())["trending"] == []


async def test_connecting_again_changes_nothing(
    migrated_url: str,
    github_world: tuple[FakeGitHub, FakeSignIn],
    sessions: Sessions,
) -> None:
    async with three_people(migrated_url, github_world) as (alice, _, _, app):
        for _ in range(3):
            await alice.connect()
        await app.state.ingestion.wait_until_idle()

        assert len((await alice.listing())["items"]) == 1
        async with sessions() as session:
            assert await session.scalar(select(func.count()).select_from(RepositoryConnection)) == 1


async def test_asking_about_a_trending_repository_makes_it_yours(
    migrated_url: str, github_world: tuple[FakeGitHub, FakeSignIn]
) -> None:
    async with three_people(migrated_url, github_world) as (alice, bob, carol, app):
        await alice.connect()
        await app.state.ingestion.wait_until_idle()
        await bob.connect()
        trending = (await carol.listing())["trending"][0]

        started = await carol.post("/conversations", {"repository_id": trending["id"]})
        assert started.status_code == 201, started.text

        after = await carol.listing()
        assert [r["id"] for r in after["items"]] == [trending["id"]]
        assert after["trending"] == []
        # it counts as a third person now
        assert [e.user_count for e in (await _outsider(app)).trending] == [3]


async def _outsider(app: Any) -> repositories.RepositoryList:
    async with app.state.session_factory() as session:
        stranger = await add_user(session, 999)
        await session.commit()
        return await repositories.list_repositories(
            session, owner_id=stranger, limit=20, cursor=None
        )


async def test_the_list_needs_sign_in(
    migrated_url: str, github_world: tuple[FakeGitHub, FakeSignIn]
) -> None:
    async with three_people(migrated_url, github_world) as (alice, _, _, _):
        anonymous = await alice.client.get("/api/v1/repositories")
        assert anonymous.status_code == 401


async def test_the_database_allows_one_row_per_user_and_repository(sessions: Sessions) -> None:
    async with sessions.begin() as session:
        me = await add_user(session, 1)
        repository = await make_repository(session)
        await connect(session, me, repository)

        with pytest.raises(IntegrityError):
            async with session.begin_nested():
                await connect(session, me, repository)
