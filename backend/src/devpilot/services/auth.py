import hashlib
import secrets
import uuid
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from devpilot.db.models import AuthSession, User
from devpilot.github.oauth import GitHubIdentity

LOCAL_GITHUB_ID = 0


@dataclass(frozen=True)
class CurrentUser:
    id: uuid.UUID
    github_id: int
    login: str


async def sign_in(session: AsyncSession, identity: GitHubIdentity, ttl: timedelta) -> str:
    """Record the user and start a session. Returns the token, which isn't stored."""
    token = secrets.token_urlsafe(32)
    upsert = (
        insert(User)
        .values(github_id=identity.id, login=identity.login)
        .on_conflict_do_update(
            index_elements=[User.github_id],
            set_={"login": identity.login, "last_login_at": func.now()},
        )
        .returning(User.id)
    )
    async with session.begin():
        user_id = (await session.execute(upsert)).scalar_one()
        await delete_expired_sessions(session)
        session.add(
            AuthSession(user_id=user_id, token_hash=_hash(token), expires_at=func.now() + ttl)
        )
    return token


# who owns what is made without sign-in; GitHub ids start at 1
async def local_user_id(session: AsyncSession) -> uuid.UUID:
    upsert = (
        insert(User)
        .values(github_id=LOCAL_GITHUB_ID, login="local")
        .on_conflict_do_update(index_elements=[User.github_id], set_={"login": "local"})
        .returning(User.id)
    )
    return (await session.execute(upsert)).scalar_one()


async def find_user(session: AsyncSession, token: str) -> CurrentUser | None:
    row = (
        await session.execute(
            select(User.id, User.github_id, User.login)
            .join(AuthSession, AuthSession.user_id == User.id)
            .where(AuthSession.token_hash == _hash(token), AuthSession.expires_at > func.now())
        )
    ).one_or_none()
    return None if row is None else CurrentUser(*row)


async def sign_out(session: AsyncSession, token: str) -> None:
    async with session.begin():
        await session.execute(delete(AuthSession).where(AuthSession.token_hash == _hash(token)))


async def delete_expired_sessions(session: AsyncSession) -> None:
    await session.execute(delete(AuthSession).where(AuthSession.expires_at <= func.now()))


def _hash(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()
