import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from devpilot.db.models import ACTIVE_RUN_STATUSES, AgentRun, RunEvent
from devpilot.services.run_log import TERMINAL_EVENTS, RunNotifier

HEARTBEAT = ": ping\n\n"
BATCH_SIZE = 200


def format_event(event_id: int, type_: str, payload: dict[str, Any]) -> str:
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return f"id: {event_id}\nevent: {type_}\ndata: {data}\n\n"


# Replay and live streaming are the same loop: read everything after the last id sent, then wait
# to be woken. Listening starts before the first read, so an event written in between isn't lost.
async def stream_run_events(
    sessions: async_sessionmaker[AsyncSession],
    notifier: RunNotifier,
    run_id: uuid.UUID,
    after: int,
    heartbeat_seconds: float,
) -> AsyncIterator[str]:
    with notifier.listen(run_id) as wake:
        while True:
            wake.clear()
            async with sessions() as session:
                # read before the events: if the run had finished, they are all there
                status = await session.scalar(select(AgentRun.status).where(AgentRun.id == run_id))
                events = list(
                    await session.scalars(
                        select(RunEvent)
                        .where(RunEvent.run_id == run_id, RunEvent.id > after)
                        .order_by(RunEvent.id)
                        .limit(BATCH_SIZE)
                    )
                )
            for event in events:
                yield format_event(event.id, event.type, event.payload)
                after = event.id
                if event.type in TERMINAL_EVENTS:
                    return
            if len(events) == BATCH_SIZE:
                continue
            if status not in ACTIVE_RUN_STATUSES:
                return
            try:
                async with asyncio.timeout(heartbeat_seconds):
                    await wake.wait()
            except TimeoutError:
                yield HEARTBEAT
