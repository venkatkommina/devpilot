import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import StreamingResponse

from devpilot.api.dependencies import RunManagerDep, SessionDep, SettingsDep
from devpilot.api.schemas import (
    RunOut,
    SubmitMessageRequest,
    SubmitMessageResponse,
    ToolCallOut,
)
from devpilot.api.security import rate_limit
from devpilot.api.sse import stream_run_events
from devpilot.services import runs

MAX_EVENT_ID = 2**63 - 1

router = APIRouter(tags=["runs"])


@router.post(
    "/conversations/{conversation_id}/messages",
    status_code=202,
    dependencies=[Depends(rate_limit)],
)
async def submit_message(
    conversation_id: uuid.UUID,
    body: SubmitMessageRequest,
    session: SessionDep,
    settings: SettingsDep,
    manager: RunManagerDep,
    idempotency_key: Annotated[str | None, Header(min_length=1, max_length=128)] = None,
) -> SubmitMessageResponse:
    submission = await runs.submit_message(
        session, settings, conversation_id, body.content, idempotency_key
    )
    if submission.created:
        manager.start(submission.run.id)
    return SubmitMessageResponse.model_validate(submission, from_attributes=True)


@router.get("/runs/{run_id}")
async def get_run(run_id: uuid.UUID, session: SessionDep) -> RunOut:
    return await _run_out(session, run_id)


@router.post("/runs/{run_id}/cancel", status_code=202)
async def cancel_run(run_id: uuid.UUID, session: SessionDep, manager: RunManagerDep) -> RunOut:
    async with session.begin():
        await runs.get_run(session, run_id)
    if not await manager.cancel(run_id):
        raise runs.already_finished(run_id)
    return await _run_out(session, run_id)


@router.get("/runs/{run_id}/events")
async def run_events(
    run_id: uuid.UUID,
    request: Request,
    settings: SettingsDep,
    last_event_id: Annotated[int | None, Header(ge=0, le=MAX_EVENT_ID)] = None,
    after: Annotated[int, Query(ge=0, le=MAX_EVENT_ID)] = 0,
) -> StreamingResponse:
    sessions = request.app.state.session_factory
    # not SessionDep, which would keep a connection for as long as the stream is open
    async with sessions() as session:
        await runs.get_run(session, run_id)
    events = stream_run_events(
        sessions,
        request.app.state.notifier,
        run_id,
        after if last_event_id is None else last_event_id,
        settings.sse_heartbeat_seconds,
    )
    return StreamingResponse(
        events,
        media_type="text/event-stream",
        # stops proxies from buffering the stream
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


async def _run_out(session: SessionDep, run_id: uuid.UUID) -> RunOut:
    run, tool_calls = await runs.get_run(session, run_id)
    out = RunOut.model_validate(run)
    out.tool_calls = [ToolCallOut.model_validate(call) for call in tool_calls]
    return out
