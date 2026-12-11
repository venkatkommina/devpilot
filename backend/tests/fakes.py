import asyncio
import uuid
from collections.abc import AsyncIterator
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from pydantic import Field

USAGE = {"input_tokens": 100, "output_tokens": 10, "total_tokens": 110}


def plan(*steps: str) -> AIMessage:
    return calls(("Plan", {"steps": list(steps or ("Look around.", "Read the code."))}))


def calls(*tool_calls: tuple[str, dict[str, Any]]) -> AIMessage:
    return AIMessage(
        content="",
        tool_calls=[
            {"name": name, "args": args, "id": f"call_{uuid.uuid4().hex[:8]}"}
            for name, args in tool_calls
        ],
        usage_metadata=USAGE,
    )


def say(text: str) -> AIMessage:
    return AIMessage(content=text, usage_metadata=USAGE)


class FakeModel(BaseChatModel):
    # a float means: hang for that many seconds; an event: wait until it is set
    script: list[Any]
    requests: list[list[BaseMessage]] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "fake"

    def bind_tools(self, tools: Any, **kwargs: Any) -> "FakeModel":
        return self

    async def _next(self, messages: list[BaseMessage]) -> AIMessage:
        self.requests.append(list(messages))
        return await self._play(messages)

    async def _play(self, messages: list[BaseMessage]) -> AIMessage:
        assert self.script, "the model was called more often than scripted"
        step = self.script.pop(0)
        if isinstance(step, float):
            await asyncio.sleep(step)
            return await self._play(messages)
        if isinstance(step, asyncio.Event):
            await step.wait()
            return await self._play(messages)
        if isinstance(step, Exception):
            raise step
        if isinstance(step, AIMessage):
            return step
        response: AIMessage = step(messages)
        return response

    def _generate(self, *args: Any, **kwargs: Any) -> ChatResult:
        raise NotImplementedError

    async def _agenerate(
        self, messages: list[BaseMessage], *args: Any, **kwargs: Any
    ) -> ChatResult:
        return ChatResult(generations=[ChatGeneration(message=await self._next(messages))])

    async def _astream(
        self, messages: list[BaseMessage], *args: Any, **kwargs: Any
    ) -> AsyncIterator[ChatGenerationChunk]:
        response = await self._next(messages)
        text = str(response.text)
        for start in range(0, len(text), 50):
            yield ChatGenerationChunk(message=AIMessageChunk(content=text[start : start + 50]))
        yield ChatGenerationChunk(
            message=AIMessageChunk(content="", usage_metadata=response.usage_metadata)
        )


class MemoryRecorder:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []
        self.input_tokens = 0
        self.output_tokens = 0

    async def emit(self, type_: str, payload: dict[str, Any]) -> None:
        self.events.append((type_, payload))

    async def add_usage(self, input_tokens: int, output_tokens: int) -> None:
        self.input_tokens += input_tokens
        self.output_tokens += output_tokens

    async def tool_started(
        self, tool_call_id: uuid.UUID, tool_name: str, arguments: dict[str, Any]
    ) -> None:
        await self.emit("tool.started", {"tool_name": tool_name, "arguments": arguments})

    async def tool_succeeded(
        self,
        tool_call_id: uuid.UUID,
        tool_name: str,
        latency_ms: int,
        summary: str,
        result_preview: str,
    ) -> None:
        await self.emit("tool.completed", {"tool_name": tool_name, "summary": summary})

    async def tool_failed(
        self,
        tool_call_id: uuid.UUID,
        tool_name: str,
        latency_ms: int,
        error_code: str,
        message: str,
    ) -> None:
        await self.emit("tool.failed", {"tool_name": tool_name, "error_code": error_code})

    def types(self) -> list[str]:
        return [type_ for type_, _ in self.events]
