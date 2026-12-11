import asyncio
import logging
import uuid
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass

from langchain_core.language_models import BaseChatModel
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import aliased

from devpilot.agent.context import RunContext, ToolClient, Turn
from devpilot.agent.graph import run_agent
from devpilot.agent.llm import LLMError
from devpilot.agent.mcp_client import McpUnavailableError, RepositoryContext
from devpilot.core.config import Settings
from devpilot.db.models import (
    AgentRun,
    Conversation,
    Message,
    Repository,
    RepositorySnapshot,
    RunStatus,
)
from devpilot.services.run_log import RunLog, RunNotifier

HISTORY_TURNS = 6

logger = logging.getLogger(__name__)

type ModelFactory = Callable[[], BaseChatModel]
type ToolConnector = Callable[[RepositoryContext], AbstractAsyncContextManager[ToolClient]]


@dataclass(frozen=True)
class RunInput:
    question: str
    model: str
    repository: str
    commit_sha: str
    history: list[Turn]


class RunManager:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        notifier: RunNotifier,
        settings: Settings,
        create_model: ModelFactory,
        connect_tools: ToolConnector,
    ) -> None:
        self._sessions = sessions
        self._notifier = notifier
        self._timeout = settings.agent_run_timeout_seconds
        self._max_tool_calls = settings.agent_max_tool_calls
        self._create_model = create_model
        self._connect_tools = connect_tools
        self._tasks: dict[uuid.UUID, asyncio.Task[None]] = {}

    def start(self, run_id: uuid.UUID) -> None:
        task = asyncio.create_task(self._execute(run_id))
        self._tasks[run_id] = task
        task.add_done_callback(lambda _: self._tasks.pop(run_id, None))

    async def cancel(self, run_id: uuid.UUID) -> bool:
        # recorded first, so the run is cancelled even if its task never got to start
        cancelled = await self._log(run_id).fail(
            RunStatus.CANCELLED, "cancelled", "The run was cancelled."
        )
        if cancelled and (task := self._tasks.get(run_id)):
            task.cancel()
        return cancelled

    async def wait_until_idle(self) -> None:
        while self._tasks:
            await asyncio.gather(*self._tasks.values(), return_exceptions=True)

    async def shutdown(self) -> None:
        interrupted = list(self._tasks)
        for task in self._tasks.values():
            task.cancel()
        await self.wait_until_idle()
        for run_id in interrupted:
            await self._record_failure(
                run_id,
                RunStatus.FAILED,
                "interrupted",
                "The server shut down before the run finished.",
            )

    async def _execute(self, run_id: uuid.UUID) -> None:
        extra = {"run_id": str(run_id)}
        deadline = asyncio.timeout(self._timeout)
        try:
            async with deadline:
                await self._run(run_id)
        except TimeoutError:
            if deadline.expired():
                await self._record_failure(
                    run_id, RunStatus.TIMED_OUT, "timeout", "The run took too long."
                )
            else:
                logger.exception("run crashed", extra=extra)
                await self._record_crash(run_id)
        except McpUnavailableError:
            logger.exception("mcp server unavailable", extra=extra)
            await self._record_failure(
                run_id,
                RunStatus.FAILED,
                "mcp_unavailable",
                "The repository tools are unavailable. Try again later.",
            )
        except LLMError as exc:
            await self._record_failure(run_id, RunStatus.FAILED, exc.code, exc.message)
        except Exception:
            logger.exception("run crashed", extra=extra)
            await self._record_crash(run_id)

    async def _run(self, run_id: uuid.UUID) -> None:
        run = await self._claim(run_id)
        if run is None:
            return
        log = self._log(run_id)
        await log.emit("run.started", {"model": run.model})
        model = self._create_model()
        async with self._connect_tools(RepositoryContext(run.repository, run.commit_sha)) as tools:
            context = RunContext(
                repository=run.repository,
                commit_sha=run.commit_sha,
                model=model,
                tools=tools,
                tool_definitions=await tools.list_tools(),
                recorder=log,
                history=run.history,
                max_tool_calls=self._max_tool_calls,
            )
            state = await run_agent(run.question, context)
            assert state["answer"] is not None  # noqa: S101
            await log.succeed(state["answer"], state["citations"])
        logger.info(
            "run completed",
            extra={
                "run_id": str(run_id),
                "tool_calls": state["tool_calls_used"],
                "stop_reason": state["stop_reason"],
            },
        )

    async def _claim(self, run_id: uuid.UUID) -> RunInput | None:
        async with self._sessions.begin() as session:
            claimed = await session.execute(
                update(AgentRun)
                .where(AgentRun.id == run_id, AgentRun.status == RunStatus.QUEUED)
                .values(status=RunStatus.RUNNING, started_at=func.now())
                .returning(AgentRun.conversation_id, AgentRun.user_message_id, AgentRun.model)
            )
            run = claimed.one_or_none()
            if run is None:
                return None
            repository = (
                await session.execute(
                    select(Repository.owner, Repository.name, RepositorySnapshot.commit_sha)
                    .select_from(Conversation)
                    .join(Repository, Repository.id == Conversation.repository_id)
                    .join(RepositorySnapshot, RepositorySnapshot.id == Conversation.snapshot_id)
                    .where(Conversation.id == run.conversation_id)
                )
            ).one()
            question = await session.scalar(
                select(Message.content).where(Message.id == run.user_message_id)
            )
            assert question is not None  # noqa: S101
            history = await _history(session, run.conversation_id)
        return RunInput(
            question=question,
            model=run.model,
            repository=f"{repository.owner}/{repository.name}",
            commit_sha=repository.commit_sha,
            history=history,
        )

    async def _record_crash(self, run_id: uuid.UUID) -> None:
        await self._record_failure(
            run_id, RunStatus.FAILED, "internal_error", "An unexpected error occurred."
        )

    async def _record_failure(
        self, run_id: uuid.UUID, status: RunStatus, error_code: str, message: str
    ) -> None:
        try:
            if await self._log(run_id).fail(status, error_code, message):
                logger.warning(
                    "run did not succeed",
                    extra={"run_id": str(run_id), "status": status, "error_code": error_code},
                )
        except Exception:
            # the startup sweeper will pick it up
            logger.exception("could not record run failure", extra={"run_id": str(run_id)})

    def _log(self, run_id: uuid.UUID) -> RunLog:
        return RunLog(self._sessions, self._notifier, run_id)


# only answered questions; a failed one would leave the model a question with no reply
async def _history(session: AsyncSession, conversation_id: uuid.UUID) -> list[Turn]:
    question, answer = aliased(Message), aliased(Message)
    rows = await session.execute(
        select(question.content, answer.content)
        .select_from(AgentRun)
        .join(question, question.id == AgentRun.user_message_id)
        .join(answer, answer.run_id == AgentRun.id)
        .where(AgentRun.conversation_id == conversation_id)
        .order_by(AgentRun.created_at.desc())
        .limit(HISTORY_TURNS)
    )
    return [Turn(asked, answered) for asked, answered in reversed(rows.all())]
