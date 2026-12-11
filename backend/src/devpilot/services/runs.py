import math
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from devpilot.core.config import Settings
from devpilot.core.errors import AppError
from devpilot.db.models import AgentRun, Conversation, Message, MessageRole, ToolCall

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
) -> Submission:
    async with session.begin():
        if await session.get(Conversation, conversation_id) is None:
            raise AppError(
                404, "conversation-not-found", "Conversation not found", "No such conversation."
            )
        if existing := await _find_by_key(session, conversation_id, idempotency_key):
            return existing
        await _check_daily_budget(session, settings.daily_token_budget)
    if not settings.llm_model or settings.llm_api_key is None:
        raise AppError(
            503,
            "llm-not-configured",
            "Language model not configured",
            "The server has no language model configured.",
        )
    try:
        async with session.begin():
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


async def get_run(session: AsyncSession, run_id: uuid.UUID) -> tuple[AgentRun, list[ToolCall]]:
    run = await session.get(AgentRun, run_id, populate_existing=True)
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
async def _check_daily_budget(session: AsyncSession, budget: int) -> None:
    now = datetime.now(UTC)
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    used = await session.scalar(
        select(func.coalesce(func.sum(AgentRun.input_tokens + AgentRun.output_tokens), 0)).where(
            AgentRun.created_at >= today
        )
    )
    if (used or 0) >= budget:
        reset = math.ceil((today + timedelta(days=1) - now).total_seconds())
        raise AppError(
            429,
            "daily-budget-exhausted",
            "Daily budget exhausted",
            "The daily token budget has been used up. It resets at midnight UTC.",
            headers={"Retry-After": str(reset)},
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
