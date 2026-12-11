import asyncio
import uuid
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from devpilot.agent.state import Citation
from devpilot.db.models import (
    ACTIVE_RUN_STATUSES,
    AgentRun,
    Conversation,
    Message,
    MessageRole,
    RunEvent,
    RunStatus,
    ToolCall,
    ToolCallStatus,
)

TERMINAL_EVENTS = ("run.completed", "run.failed")


# Only wakes up listeners; they read the events from the database. A single API instance is
# assumed (ADR-009).
class RunNotifier:
    def __init__(self) -> None:
        self._listeners: dict[uuid.UUID, set[asyncio.Event]] = {}

    @contextmanager
    def listen(self, run_id: uuid.UUID) -> Iterator[asyncio.Event]:
        wake = asyncio.Event()
        self._listeners.setdefault(run_id, set()).add(wake)
        try:
            yield wake
        finally:
            listeners = self._listeners[run_id]
            listeners.discard(wake)
            if not listeners:
                del self._listeners[run_id]

    def notify(self, run_id: uuid.UUID) -> None:
        for wake in self._listeners.get(run_id, ()):
            wake.set()


class RunLog:
    """Writes one run's progress, each step in its own short transaction.

    Every write that adds an event first locks the run row. That makes event ids increase in
    commit order, so a reader never skips one, and stops anything being added after the run
    has finished.
    """

    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        notifier: RunNotifier,
        run_id: uuid.UUID,
    ) -> None:
        self._sessions = sessions
        self._notifier = notifier
        self._run_id = run_id

    async def emit(self, type_: str, payload: dict[str, Any]) -> None:
        async with self._sessions.begin() as session:
            if not await _lock_active_run(session, self._run_id):
                return
            add_event(session, self._run_id, type_, payload)
        self._notifier.notify(self._run_id)

    async def add_usage(self, input_tokens: int, output_tokens: int) -> None:
        async with self._sessions.begin() as session:
            await session.execute(
                update(AgentRun)
                .where(AgentRun.id == self._run_id)
                .values(
                    input_tokens=AgentRun.input_tokens + input_tokens,
                    output_tokens=AgentRun.output_tokens + output_tokens,
                )
            )

    async def tool_started(
        self, tool_call_id: uuid.UUID, tool_name: str, arguments: dict[str, Any]
    ) -> None:
        async with self._sessions.begin() as session:
            if not await _lock_active_run(session, self._run_id):
                return
            session.add(
                ToolCall(
                    id=tool_call_id,
                    run_id=self._run_id,
                    tool_name=_clean(tool_name),
                    arguments=_clean(arguments),
                )
            )
            await session.execute(
                update(AgentRun)
                .where(AgentRun.id == self._run_id)
                .values(tool_call_count=AgentRun.tool_call_count + 1)
            )
            add_event(
                session,
                self._run_id,
                "tool.started",
                {"tool_call_id": str(tool_call_id), "tool_name": tool_name, "arguments": arguments},
            )
        self._notifier.notify(self._run_id)

    async def tool_succeeded(
        self,
        tool_call_id: uuid.UUID,
        tool_name: str,
        latency_ms: int,
        summary: str,
        result_preview: str,
    ) -> None:
        await self._finish_tool_call(
            tool_call_id,
            "tool.completed",
            {"tool_name": tool_name, "latency_ms": latency_ms, "summary": summary},
            status=ToolCallStatus.SUCCEEDED,
            latency_ms=latency_ms,
            result_preview=_clean(result_preview),
        )

    async def tool_failed(
        self,
        tool_call_id: uuid.UUID,
        tool_name: str,
        latency_ms: int,
        error_code: str,
        message: str,
    ) -> None:
        await self._finish_tool_call(
            tool_call_id,
            "tool.failed",
            {"tool_name": tool_name, "error_code": error_code, "message": message},
            status=ToolCallStatus.FAILED,
            latency_ms=latency_ms,
            error_code=error_code,
        )

    async def succeed(self, answer: str, citations: Sequence[Citation]) -> None:
        async with self._sessions.begin() as session:
            finished = await session.execute(
                update(AgentRun)
                .where(AgentRun.id == self._run_id, AgentRun.status.in_(ACTIVE_RUN_STATUSES))
                .values(status=RunStatus.SUCCEEDED, finished_at=func.now())
                .returning(
                    AgentRun.conversation_id,
                    AgentRun.input_tokens,
                    AgentRun.output_tokens,
                    AgentRun.tool_call_count,
                )
            )
            run = finished.one_or_none()
            if run is None:
                return
            message = Message(
                conversation_id=run.conversation_id,
                role=MessageRole.ASSISTANT,
                content=_clean(answer),
                citations=_clean(list(citations)),
                run_id=self._run_id,
            )
            session.add(message)
            await session.flush()
            await session.execute(
                update(Conversation)
                .where(Conversation.id == run.conversation_id)
                .values(updated_at=func.now())
            )
            add_event(
                session,
                self._run_id,
                "answer.completed",
                {"message_id": str(message.id), "content": answer, "citations": list(citations)},
            )
            # flushed separately so the terminal event gets the higher id
            await session.flush()
            add_event(
                session,
                self._run_id,
                "run.completed",
                {
                    "status": RunStatus.SUCCEEDED,
                    "input_tokens": run.input_tokens,
                    "output_tokens": run.output_tokens,
                    "tool_call_count": run.tool_call_count,
                },
            )
        self._notifier.notify(self._run_id)

    async def fail(self, status: RunStatus, error_code: str, message: str) -> bool:
        async with self._sessions.begin() as session:
            changed = await fail_run(session, self._run_id, status, error_code, message)
        if changed:
            self._notifier.notify(self._run_id)
        return changed

    async def _finish_tool_call(
        self,
        tool_call_id: uuid.UUID,
        event: str,
        payload: dict[str, Any],
        **values: Any,
    ) -> None:
        async with self._sessions.begin() as session:
            if not await _lock_active_run(session, self._run_id):
                return
            await session.execute(
                update(ToolCall)
                .where(ToolCall.id == tool_call_id)
                .values(finished_at=func.now(), **values)
            )
            add_event(session, self._run_id, event, {"tool_call_id": str(tool_call_id), **payload})
        self._notifier.notify(self._run_id)


async def fail_run(
    session: AsyncSession, run_id: uuid.UUID, status: RunStatus, error_code: str, message: str
) -> bool:
    # conditional, so whichever of cancel, timeout and failure comes first wins
    updated = await session.scalar(
        update(AgentRun)
        .where(AgentRun.id == run_id, AgentRun.status.in_(ACTIVE_RUN_STATUSES))
        .values(
            status=status,
            error_code=error_code,
            error_message=message,
            finished_at=func.now(),
        )
        .returning(AgentRun.id)
    )
    if updated is None:
        return False
    await session.execute(
        update(ToolCall)
        .where(ToolCall.run_id == run_id, ToolCall.status == ToolCallStatus.RUNNING)
        .values(status=ToolCallStatus.FAILED, error_code=error_code, finished_at=func.now())
    )
    add_event(
        session,
        run_id,
        "run.failed",
        {"status": status, "error_code": error_code, "message": message},
    )
    return True


def add_event(
    session: AsyncSession, run_id: uuid.UUID, type_: str, payload: dict[str, Any]
) -> None:
    session.add(
        RunEvent(run_id=run_id, type=type_, payload=_clean({"run_id": str(run_id), **payload}))
    )


async def _lock_active_run(session: AsyncSession, run_id: uuid.UUID) -> bool:
    status = await session.scalar(
        select(AgentRun.status).where(AgentRun.id == run_id).with_for_update()
    )
    return status in ACTIVE_RUN_STATUSES


# Postgres rejects NUL characters, and the model can send them
def _clean(value: Any) -> Any:
    if isinstance(value, str):
        return value.replace("\x00", "")
    if isinstance(value, dict):
        return {_clean(key): _clean(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_clean(item) for item in value]
    return value
