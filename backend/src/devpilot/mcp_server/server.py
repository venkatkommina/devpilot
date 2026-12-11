import json
import logging
import time
from importlib.metadata import version
from typing import Any

from mcp import MCPError, types
from mcp.server import Server, ServerRequestContext
from pydantic import ValidationError

from devpilot.github.client import GitHubError, GitHubNotFoundError, GitHubRateLimitError
from devpilot.mcp_server.errors import ErrorCode, ToolFailure
from devpilot.mcp_server.tools import TOOLS, Services, ToolDefinition

SERVER_NAME = "devpilot"

logger = logging.getLogger(__name__)


def create_server(services: Services) -> Server[Any]:
    tools = {tool.name: tool for tool in TOOLS}

    async def list_tools(
        context: ServerRequestContext[Any], params: types.PaginatedRequestParams | None
    ) -> types.ListToolsResult:
        return types.ListToolsResult(tools=[_describe(tool) for tool in TOOLS])

    async def call_tool(
        context: ServerRequestContext[Any], params: types.CallToolRequestParams
    ) -> types.CallToolResult:
        tool = tools.get(params.name)
        if tool is None:
            raise MCPError(code=types.INVALID_PARAMS, message=f"Unknown tool: {params.name}")
        started = time.perf_counter()
        error_code: str | None = None
        try:
            output = await _run(services, tool, params.arguments or {})
        except ToolFailure as failure:
            error_code = failure.code
            return _error_result(failure)
        except Exception:
            error_code = "INTERNAL"
            logger.exception("tool crashed", extra={"tool_name": tool.name})
            # exception text can contain SQL or connection details
            raise MCPError(code=types.INTERNAL_ERROR, message="Internal server error") from None
        finally:
            logger.info(
                "tool called",
                extra={
                    "tool_name": tool.name,
                    "error_code": error_code,
                    "latency_ms": round((time.perf_counter() - started) * 1000, 2),
                },
            )
        return types.CallToolResult(
            content=[types.TextContent(text=json.dumps(output))], structured_content=output
        )

    return Server(
        SERVER_NAME,
        version=version("devpilot"),
        instructions="Read-only access to snapshots of GitHub repositories pinned to a commit.",
        on_list_tools=list_tools,
        on_call_tool=call_tool,
    )


def _describe(tool: ToolDefinition) -> types.Tool:
    return types.Tool(
        name=tool.name,
        description=tool.description,
        input_schema=tool.input_model.model_json_schema(),
        output_schema=tool.output_model.model_json_schema(mode="serialization"),
        annotations=types.ToolAnnotations(read_only_hint=True, open_world_hint=tool.calls_github),
    )


async def _run(
    services: Services, tool: ToolDefinition, arguments: dict[str, Any]
) -> dict[str, Any]:
    try:
        parsed = tool.input_model.model_validate(arguments)
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(map(str, error['loc'])) or 'arguments'}: {error['msg']}"
            for error in exc.errors()
        )
        raise ToolFailure(ErrorCode.INVALID_ARGUMENT, problems) from None
    try:
        output = await tool.handler(services, parsed)
    except GitHubNotFoundError as exc:
        raise ToolFailure(ErrorCode.NOT_FOUND, str(exc)) from None
    except GitHubRateLimitError as exc:
        wait = f" Retry in {exc.retry_after} seconds." if exc.retry_after is not None else ""
        raise ToolFailure(ErrorCode.RATE_LIMITED, f"{exc}{wait}") from None
    except GitHubError as exc:
        raise ToolFailure(ErrorCode.UPSTREAM_ERROR, str(exc)) from None
    return output.model_dump(mode="json")


def _error_result(failure: ToolFailure) -> types.CallToolResult:
    body = {"error": {"code": failure.code.value, "message": failure.message}}
    # not structured_content: some clients check that against the output schema even on errors
    return types.CallToolResult(content=[types.TextContent(text=json.dumps(body))], is_error=True)
