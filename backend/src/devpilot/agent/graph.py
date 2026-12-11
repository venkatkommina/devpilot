import json
import time
from typing import Any, Literal, cast

from langchain_core.messages import (
    AIMessage,
    AnyMessage,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime
from pydantic import BaseModel, Field

from devpilot.agent import llm
from devpilot.agent.citations import verify_citations
from devpilot.agent.context import RunContext
from devpilot.agent.prompting import render
from devpilot.agent.state import AgentState
from devpilot.agent.tool_execution import execute_tool_calls

MAX_PLAN_STEPS = 5
FALLBACK_PLAN = ["Search the repository for code related to the question and read it."]
# answer text is sent in chunks so that each token doesn't become a database row
DELTA_MIN_CHARS = 120
DELTA_MAX_SECONDS = 0.5
BUDGET_MESSAGE = "Not run: the tool call budget for this question is used up."


class Plan(BaseModel):
    """The plan for investigating the question."""

    steps: list[str] = Field(description="2 to 5 short investigation steps.")


async def load_context(state: AgentState, runtime: Runtime[RunContext]) -> dict[str, Any]:
    context = runtime.context
    system = render(
        "system",
        repository=context.repository,
        commit_sha=context.commit_sha,
        boundary=context.boundary,
    )
    return {"messages": [SystemMessage(system), *_history(context)]}


async def plan(state: AgentState, runtime: Runtime[RunContext]) -> dict[str, Any]:
    context = runtime.context
    request = HumanMessage(render("plan", question=state["question"]))
    result = await llm.invoke(
        context.model.with_structured_output(Plan, include_raw=True),
        [*state["messages"], request],
        delay=context.retry_delay_seconds,
    )
    assert isinstance(result, dict)  # noqa: S101
    await _record_usage(context, result["raw"])
    parsed = result["parsed"]
    steps = [step.strip() for step in parsed.steps if step.strip()] if parsed else []
    steps = steps[:MAX_PLAN_STEPS] or FALLBACK_PLAN
    await context.recorder.emit("plan.created", {"steps": steps})
    instructions = render(
        "investigate",
        question=state["question"],
        plan="\n".join(f"{number}. {step}" for number, step in enumerate(steps, 1)),
    )
    return {"plan": steps, "messages": [HumanMessage(instructions)]}


async def agent(state: AgentState, runtime: Runtime[RunContext]) -> dict[str, Any]:
    context = runtime.context
    response = await llm.invoke(
        context.model.bind_tools(list(context.tool_definitions)),
        state["messages"],
        delay=context.retry_delay_seconds,
    )
    await _record_usage(context, response)
    return {"messages": [response]}


def route_after_agent(
    state: AgentState, runtime: Runtime[RunContext]
) -> Literal["tools", "force_answer", "synthesize"]:
    last = state["messages"][-1]
    if not isinstance(last, AIMessage) or not last.tool_calls:
        return "synthesize"
    if state["tool_calls_used"] >= runtime.context.max_tool_calls:
        return "force_answer"
    return "tools"


async def tools(state: AgentState, runtime: Runtime[RunContext]) -> dict[str, Any]:
    last = state["messages"][-1]
    assert isinstance(last, AIMessage)  # noqa: S101
    remaining = runtime.context.max_tool_calls - state["tool_calls_used"]
    allowed, skipped = last.tool_calls[:remaining], last.tool_calls[remaining:]
    messages, evidence = await execute_tool_calls(runtime.context, allowed)
    return {
        "messages": [*messages, *(_not_run(call["id"]) for call in skipped)],
        "evidence": evidence,
        "tool_calls_used": state["tool_calls_used"] + len(allowed),
    }


async def force_answer(state: AgentState) -> dict[str, Any]:
    last = state["messages"][-1]
    assert isinstance(last, AIMessage)  # noqa: S101
    return {
        "messages": [_not_run(call["id"]) for call in last.tool_calls],
        "stop_reason": "budget_exhausted",
    }


async def synthesize(state: AgentState, runtime: Runtime[RunContext]) -> dict[str, Any]:
    context = runtime.context
    system = render(
        "synthesize_system",
        repository=context.repository,
        commit_sha=context.commit_sha,
        boundary=context.boundary,
    )
    budget_note = (
        "You ran out of tool calls before finishing, so say what is still unconfirmed.\n"
        if state["stop_reason"] == "budget_exhausted"
        else ""
    )
    request = render(
        "synthesize",
        question=state["question"],
        evidence=_transcript(state["messages"]),
        notes=_notes(state["messages"]),
        budget_note=budget_note,
    )

    pending: list[str] = []
    last_sent = time.monotonic()

    async def flush() -> None:
        nonlocal last_sent
        if pending:
            text = "".join(pending)
            pending.clear()
            await context.recorder.emit("answer.delta", {"text": text})
        last_sent = time.monotonic()

    async def on_text(text: str) -> None:
        pending.append(text)
        long_enough = sum(map(len, pending)) >= DELTA_MIN_CHARS
        if long_enough or time.monotonic() - last_sent >= DELTA_MAX_SECONDS:
            await flush()

    response = await llm.stream(
        context.model,
        [SystemMessage(system), *_history(context), HumanMessage(request)],
        on_text,
        delay=context.retry_delay_seconds,
    )
    await flush()
    await _record_usage(context, response)
    answer = str(response.text)
    if not answer.strip():
        raise llm.LLMError("llm_error", "The model returned an empty answer.")
    return {"answer": answer, "stop_reason": state["stop_reason"] or "answered"}


async def check_citations(state: AgentState, runtime: Runtime[RunContext]) -> dict[str, Any]:
    citations = verify_citations(
        state["answer"] or "", state["evidence"], runtime.context.commit_sha
    )
    return {"citations": citations}


def build_graph() -> CompiledStateGraph[AgentState, RunContext, AgentState, AgentState]:
    graph = StateGraph(AgentState, context_schema=RunContext)
    graph.add_node("load_context", load_context)
    graph.add_node("plan", plan)
    graph.add_node("agent", agent)
    graph.add_node("tools", tools)
    graph.add_node("force_answer", force_answer)
    graph.add_node("synthesize", synthesize)
    graph.add_node("verify_citations", check_citations)

    graph.add_edge(START, "load_context")
    graph.add_edge("load_context", "plan")
    graph.add_edge("plan", "agent")
    graph.add_conditional_edges("agent", route_after_agent)
    graph.add_edge("tools", "agent")
    graph.add_edge("force_answer", "synthesize")
    graph.add_edge("synthesize", "verify_citations")
    graph.add_edge("verify_citations", END)
    return graph.compile()


_GRAPH = build_graph()


async def run_agent(question: str, context: RunContext) -> AgentState:
    initial = AgentState(
        messages=[],
        question=question,
        plan=[],
        evidence=[],
        tool_calls_used=0,
        answer=None,
        citations=[],
        stop_reason=None,
    )
    # each tool call can take two steps, plus the fixed nodes
    config = RunnableConfig(recursion_limit=2 * context.max_tool_calls + 10)
    result = await _GRAPH.ainvoke(initial, config, context=context)
    return cast(AgentState, result)


def _history(context: RunContext) -> list[BaseMessage]:
    messages: list[BaseMessage] = []
    for turn in context.history:
        messages += [HumanMessage(turn.question), AIMessage(turn.answer)]
    return messages


def _not_run(tool_call_id: str | None) -> ToolMessage:
    return ToolMessage(content=BUDGET_MESSAGE, tool_call_id=tool_call_id, status="error")


# the final call gets the results as text, which avoids each provider's rules about replaying
# tool calls without tools attached
def _transcript(messages: list[AnyMessage]) -> str:
    calls = {
        call["id"]: call
        for message in messages
        if isinstance(message, AIMessage)
        for call in message.tool_calls
    }
    results = []
    for message in messages:
        if isinstance(message, ToolMessage) and message.content != BUDGET_MESSAGE:
            call = calls[message.tool_call_id]
            results.append(f"{call['name']} {json.dumps(call['args'])}\n{message.content}")
    return "\n\n".join(results) or "(no tools were run)"


def _notes(messages: list[AnyMessage]) -> str:
    last = next((m for m in reversed(messages) if isinstance(m, AIMessage)), None)
    if last is None or last.tool_calls:
        return "(none)"
    return str(last.text) or "(none)"


async def _record_usage(context: RunContext, message: BaseMessage) -> None:
    if isinstance(message, AIMessage) and (usage := message.usage_metadata):
        await context.recorder.add_usage(usage["input_tokens"], usage["output_tokens"])
