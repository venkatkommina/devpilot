from typing import Any

import pytest
from langchain_core.messages import AIMessage
from langgraph.runtime import Runtime

from devpilot.agent.context import RunContext
from devpilot.agent.graph import route_after_agent
from devpilot.agent.state import AgentState
from tests.fakes import FakeModel, MemoryRecorder, calls, say


def route(last: AIMessage, used: int, budget: int = 3) -> str:
    context = RunContext(
        repository="octo/demo",
        commit_sha="a" * 40,
        model=FakeModel(script=[]),
        tools=None,  # type: ignore[arg-type]
        tool_definitions=[],
        recorder=MemoryRecorder(),
        max_tool_calls=budget,
    )
    state: Any = {"messages": [last], "tool_calls_used": used}
    return route_after_agent(AgentState(**state), Runtime(context=context))


@pytest.mark.parametrize("used", [0, 3, 10])
def test_goes_to_synthesis_when_no_tools_are_requested(used: int) -> None:
    assert route(say("I have enough."), used) == "synthesize"


@pytest.mark.parametrize(("used", "expected"), [(0, "tools"), (2, "tools"), (3, "force_answer")])
def test_tool_requests_are_limited_by_the_budget(used: int, expected: str) -> None:
    assert route(calls(("read_file", {"path": "a.py"})), used) == expected


def test_each_run_gets_its_own_untrusted_data_boundary() -> None:
    boundaries = {
        RunContext("o/n", "a" * 40, FakeModel(script=[]), None, [], MemoryRecorder()).boundary  # type: ignore[arg-type]
        for _ in range(3)
    }

    assert len(boundaries) == 3
