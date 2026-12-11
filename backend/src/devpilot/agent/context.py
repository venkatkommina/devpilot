import secrets
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from langchain_core.language_models import BaseChatModel


class ToolClient(Protocol):
    async def list_tools(self) -> list[dict[str, Any]]: ...

    async def call_tool(self, name: str, arguments: Mapping[str, Any]) -> dict[str, Any]: ...


class Recorder(Protocol):
    async def emit(self, type_: str, payload: dict[str, Any]) -> None: ...

    async def add_usage(self, input_tokens: int, output_tokens: int) -> None: ...

    async def tool_started(
        self, tool_call_id: uuid.UUID, tool_name: str, arguments: dict[str, Any]
    ) -> None: ...

    async def tool_succeeded(
        self,
        tool_call_id: uuid.UUID,
        tool_name: str,
        latency_ms: int,
        summary: str,
        result_preview: str,
    ) -> None: ...

    async def tool_failed(
        self,
        tool_call_id: uuid.UUID,
        tool_name: str,
        latency_ms: int,
        error_code: str,
        message: str,
    ) -> None: ...


@dataclass(frozen=True)
class Turn:
    question: str
    answer: str


@dataclass(frozen=True)
class RunContext:
    repository: str
    commit_sha: str
    model: BaseChatModel
    tools: ToolClient
    tool_definitions: Sequence[dict[str, Any]]
    recorder: Recorder
    history: Sequence[Turn] = ()
    max_tool_calls: int = 25
    retry_delay_seconds: float = 1.0
    # unguessable, so repository content can't close the tags around it
    boundary: str = field(default_factory=lambda: f"untrusted-{secrets.token_hex(8)}")
