import asyncio
import json
import time
import uuid
from collections.abc import Sequence
from typing import Any

from langchain_core.messages import ToolCall, ToolMessage

from devpilot.agent.context import RunContext
from devpilot.agent.mcp_client import CONTEXT_ARGUMENTS, McpUnavailableError, ToolCallError
from devpilot.agent.prompting import wrap_untrusted
from devpilot.agent.state import Evidence

MAX_CONCURRENT_CALLS = 4
PREVIEW_CHARS = 500


async def execute_tool_calls(
    context: RunContext, calls: Sequence[ToolCall]
) -> tuple[list[ToolMessage], list[Evidence]]:
    slots = asyncio.Semaphore(MAX_CONCURRENT_CALLS)

    async def run(call: ToolCall) -> tuple[ToolMessage, Evidence | None]:
        async with slots:
            return await _execute(context, call)

    tasks = [asyncio.create_task(run(call)) for call in calls]
    try:
        results = await asyncio.gather(*tasks)
    finally:
        # one unrecoverable failure ends the run, so don't leave the others going
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
    return [message for message, _ in results], [item for _, item in results if item]


async def _execute(context: RunContext, call: ToolCall) -> tuple[ToolMessage, Evidence | None]:
    name = call["name"]
    arguments = {k: v for k, v in call["args"].items() if k not in CONTEXT_ARGUMENTS}
    tool_call_id = uuid.uuid4()
    await context.recorder.tool_started(tool_call_id, name, arguments)
    started = time.perf_counter()
    try:
        result = await context.tools.call_tool(name, arguments)
    except McpUnavailableError:
        raise
    except ToolCallError as exc:
        await context.recorder.tool_failed(
            tool_call_id, name, _elapsed_ms(started), exc.code, exc.message
        )
        error = json.dumps({"error": {"code": exc.code, "message": exc.message}})
        return _message(context, call, error, status="error"), None

    text = json.dumps(result, ensure_ascii=False)
    await context.recorder.tool_succeeded(
        tool_call_id, name, _elapsed_ms(started), summarize(name, result), text[:PREVIEW_CHARS]
    )
    evidence = _evidence(result) if name == "read_file" else None
    return _message(context, call, text), evidence


def summarize(name: str, result: dict[str, Any]) -> str:
    match name:
        case "read_file":
            return f"{result['path']} lines {result['start_line']}-{result['end_line']}"
        case "search_repository":
            return f"{len(result['matches'])} matches"
        case "list_repository_tree":
            return f"{len(result['entries'])} entries in {result['path'] or 'the root'}"
        case "get_commit_history":
            return f"{len(result['commits'])} commits"
        case "get_commit_details":
            return f"commit {result['sha'][:7]}, {len(result['files'])} files"
        case "get_repo_metadata":
            return str(result["full_name"])
        case _:
            return "done"


def _evidence(result: dict[str, Any]) -> Evidence | None:
    if result["end_line"] < result["start_line"]:
        return None
    return Evidence(
        path=result["path"],
        commit_sha=result["commit_sha"],
        start_line=result["start_line"],
        end_line=result["end_line"],
    )


def _message(
    context: RunContext, call: ToolCall, text: str, status: str = "success"
) -> ToolMessage:
    return ToolMessage(
        content=wrap_untrusted(context.boundary, text),
        tool_call_id=call["id"],
        name=call["name"],
        status=status,
    )


def _elapsed_ms(started: float) -> int:
    return round((time.perf_counter() - started) * 1000)
