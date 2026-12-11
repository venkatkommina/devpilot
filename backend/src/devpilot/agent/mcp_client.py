import copy
import json
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

import httpx2
from mcp import Client, MCPError, types
from mcp.client.streamable_http import streamable_http_client
from pydantic import SecretStr

# set by DevPilot for every call; the model never sees or chooses them
CONTEXT_ARGUMENTS = ("repository", "commit_sha")


@dataclass(frozen=True)
class RepositoryContext:
    repository: str
    commit_sha: str


class ToolCallError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


class McpUnavailableError(ToolCallError):
    def __init__(self, message: str = "The MCP server is unavailable.") -> None:
        super().__init__("UPSTREAM_ERROR", message)


class RepositoryTools:
    def __init__(self, client: Client, context: RepositoryContext) -> None:
        self._client = client
        self._context = context

    async def list_tools(self) -> list[dict[str, Any]]:
        try:
            listed = await self._client.list_tools()
        except (MCPError, httpx2.HTTPError) as exc:
            raise McpUnavailableError("Could not list tools.") from exc
        return [to_llm_tool(tool) for tool in listed.tools]

    async def call_tool(self, name: str, arguments: Mapping[str, Any]) -> dict[str, Any]:
        try:
            result = await self._client.call_tool(name, inject_context(arguments, self._context))
        except MCPError as exc:
            if exc.code == types.INVALID_PARAMS:
                raise ToolCallError("INVALID_ARGUMENT", exc.message) from exc
            # a crashed tool and a broken server report the same code
            if not await self._is_reachable():
                raise McpUnavailableError() from exc
            raise ToolCallError("UPSTREAM_ERROR", exc.message) from exc
        except httpx2.HTTPError as exc:
            raise McpUnavailableError() from exc
        # the SDK raises RuntimeError when a result doesn't match the tool's output schema
        except RuntimeError as exc:
            raise ToolCallError("UPSTREAM_ERROR", "The tool call failed.") from exc

        if result.is_error:
            raise parse_error(result)
        content = result.structured_content
        if not isinstance(content, dict):
            raise ToolCallError("UPSTREAM_ERROR", "The tool returned no structured content.")
        return content

    async def _is_reachable(self) -> bool:
        try:
            await self._client.list_tools(cache_mode="bypass")
        except (MCPError, httpx2.HTTPError):
            return False
        return True


@asynccontextmanager
async def connect(
    url: str,
    token: SecretStr,
    context: RepositoryContext,
    *,
    timeout_seconds: float = 30.0,
    transport: httpx2.AsyncBaseTransport | None = None,
) -> AsyncIterator[RepositoryTools]:
    body_error: Exception | None = None
    try:
        async with (
            httpx2.AsyncClient(
                headers={"Authorization": f"Bearer {token.get_secret_value()}"},
                timeout=timeout_seconds,
                transport=transport,
            ) as http,
            Client(
                streamable_http_client(url, http_client=http),
                read_timeout_seconds=timeout_seconds,
            ) as client,
        ):
            try:
                yield RepositoryTools(client, context)
            except Exception as exc:
                body_error = exc
                raise
    except Exception as exc:
        # the SDK's task groups wrap whatever passes through them in an ExceptionGroup
        if body_error is not None:
            raise body_error from None
        # if the connection drops, the caller only sees a cancellation until we get here
        raise McpUnavailableError("Lost the connection to the MCP server.") from exc


def parse_error(result: types.CallToolResult) -> ToolCallError:
    text = "".join(block.text for block in result.content if isinstance(block, types.TextContent))
    try:
        error = json.loads(text)["error"]
        return ToolCallError(error["code"], error["message"])
    except (ValueError, KeyError, TypeError):
        return ToolCallError("UPSTREAM_ERROR", "The tool reported an error.")


def to_llm_tool(tool: types.Tool) -> dict[str, Any]:
    # the function-calling format that LangChain accepts for any provider
    parameters = copy.deepcopy(tool.input_schema)
    properties = parameters.get("properties", {})
    for argument in CONTEXT_ARGUMENTS:
        properties.pop(argument, None)
    required = [name for name in parameters.pop("required", []) if name not in CONTEXT_ARGUMENTS]
    if required:
        parameters["required"] = required
    return {
        "type": "function",
        "function": {
            "name": tool.name,
            "description": tool.description or "",
            "parameters": parameters,
        },
    }


def inject_context(arguments: Mapping[str, Any], context: RepositoryContext) -> dict[str, Any]:
    return {**arguments, "repository": context.repository, "commit_sha": context.commit_sha}
