import math
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from devpilot.core.config import Settings
from devpilot.core.errors import AppError
from devpilot.db.models import (
    ACTIVE_RUN_STATUSES,
    AgentRun,
    Conversation,
    Message,
    MessageRole,
    ToolCall,
    User,
)
from devpilot.services.conversations import owned_by

TITLE_CHARS = 80
ACTIVE_RUN_INDEX = "uq_agent_runs_one_active_per_conversation"


@dataclass(frozen=True)
class Submission:
    message: Message
    run: AgentRun
    created: bool


async def submit_message(
    session: AsyncSession,
    settings: Settings,
    conversation_id: uuid.UUID,
    content: str,
    idempotency_key: str | None,
    *,
    owner_id: uuid.UUID | None,
) -> Submission:
    async with session.begin():
        owned = select(Conversation.id).where(
            Conversation.id == conversation_id, owned_by(owner_id)
        )
        if await session.scalar(owned) is None:
            raise AppError(
                404, "conversation-not-found", "Conversation not found", "No such conversation."
            )
        if existing := await _find_by_key(session, conversation_id, idempotency_key):
            return existing
        await _check_budgets(session, settings, owner_id)
    if not settings.llm_model or settings.llm_api_key is None:
        raise AppError(
            503,
            "llm-not-configured",
            "Language model not configured",
            "The server has no language model configured.",
        )
    try:
        async with session.begin():
            if owner_id is not None:
                # holding the user's row means parallel requests are counted one at a time
                await session.execute(
                    select(User.id).where(User.id == owner_id).with_for_update(key_share=True)
                )
                if existing := await _find_by_key(session, conversation_id, idempotency_key):
                    return existing
                await _check_active_runs(session, settings, owner_id)
            message = Message(
                conversation_id=conversation_id, role=MessageRole.USER, content=content
            )
            session.add(message)
            await session.flush()
            run = AgentRun(
                conversation_id=conversation_id,
                user_message_id=message.id,
                provider=settings.llm_provider,
                model=settings.llm_model,
                idempotency_key=idempotency_key,
            )
            session.add(run)
            await session.flush()
            conversation = await session.get_one(Conversation, conversation_id)
            if conversation.title is None:
                conversation.title = " ".join(content.split())[:TITLE_CHARS]
            await session.refresh(message)
            await session.refresh(run)
    except IntegrityError as exc:
        # the same request sent twice at once can trip either constraint
        async with session.begin():
            if existing := await _find_by_key(session, conversation_id, idempotency_key):
                return existing
        if ACTIVE_RUN_INDEX not in str(exc.orig):
            raise
        raise AppError(
            409,
            "run-already-active",
            "Run already active",
            f"Conversation {conversation_id} already has a running agent run.",
        ) from None
    return Submission(message, run, created=True)


async def get_run(
    session: AsyncSession, run_id: uuid.UUID, *, owner_id: uuid.UUID | None
) -> tuple[AgentRun, list[ToolCall]]:
    run = await session.scalar(
        select(AgentRun)
        .join(Conversation, Conversation.id == AgentRun.conversation_id)
        .where(AgentRun.id == run_id, owned_by(owner_id))
        .execution_options(populate_existing=True)
    )
    if run is None:
        raise AppError(404, "run-not-found", "Run not found", "No such run.")
    tool_calls = await session.scalars(
        select(ToolCall).where(ToolCall.run_id == run_id).order_by(ToolCall.started_at, ToolCall.id)
    )
    return run, list(tool_calls)


def already_finished(run_id: uuid.UUID) -> AppError:
    return AppError(
        409, "run-already-finished", "Run already finished", f"Run {run_id} has already finished."
    )


# checked before a run starts, so runs already going can take the total somewhat over
async def _check_budgets(
    session: AsyncSession, settings: Settings, owner_id: uuid.UUID | None
) -> None:
    if owner_id is not None and settings.unlimited_users:
        github_id = await session.scalar(select(User.github_id).where(User.id == owner_id))
        # still counted in the totals others are held to; the active-run cap and rate limit apply
        if github_id in settings.unlimited_users:
            return
    now = datetime.now(UTC)
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    spent = select(
        func.coalesce(func.sum(AgentRun.input_tokens + AgentRun.output_tokens), 0)
    ).where(AgentRun.created_at >= today)
    reset = {"Retry-After": str(math.ceil((today + timedelta(days=1) - now).total_seconds()))}

    if (await session.scalar(spent) or 0) >= settings.daily_token_budget:
        raise AppError(
            429,
            "daily-budget-exhausted",
            "Daily budget exhausted",
            "The daily token budget has been used up. It resets at midnight UTC.",
            headers=reset,
        )
    if owner_id is None:
        return
    spent_by_user = spent.join(Conversation, Conversation.id == AgentRun.conversation_id).where(
        Conversation.user_id == owner_id
    )
    if (await session.scalar(spent_by_user) or 0) >= settings.user_daily_token_budget:
        raise AppError(
            429,
            "user-budget-exhausted",
            "Your daily budget is used up",
            "You have used your tokens for today. They reset at midnight UTC.",
            headers=reset,
        )


async def _check_active_runs(
    session: AsyncSession, settings: Settings, owner_id: uuid.UUID
) -> None:
    active = await session.scalar(
        select(func.count())
        .select_from(AgentRun)
        .join(Conversation, Conversation.id == AgentRun.conversation_id)
        .where(Conversation.user_id == owner_id, AgentRun.status.in_(ACTIVE_RUN_STATUSES))
    )
    if (active or 0) >= settings.max_active_runs_per_user:
        raise AppError(
            429,
            "too-many-active-runs",
            "Too many questions running",
            "Wait for one of your running questions to finish, or cancel it.",
        )


async def _find_by_key(
    session: AsyncSession, conversation_id: uuid.UUID, idempotency_key: str | None
) -> Submission | None:
    if idempotency_key is None:
        return None
    run = await session.scalar(
        select(AgentRun).where(
            AgentRun.conversation_id == conversation_id,
            AgentRun.idempotency_key == idempotency_key,
        )
    )
    if run is None:
        return None
    message = await session.get_one(Message, run.user_message_id)
    return Submission(message, run, created=False)
