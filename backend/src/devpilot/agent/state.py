import operator
from typing import Annotated, TypedDict

from langchain_core.messages import AnyMessage
from langgraph.graph.message import add_messages


class Evidence(TypedDict):
    path: str
    commit_sha: str
    start_line: int
    end_line: int


class Citation(TypedDict):
    path: str
    start_line: int
    end_line: int
    commit_sha: str
    verified: bool


class AgentState(TypedDict):
    messages: Annotated[list[AnyMessage], add_messages]
    question: str
    plan: list[str]
    evidence: Annotated[list[Evidence], operator.add]
    tool_calls_used: int
    answer: str | None
    citations: list[Citation]
    stop_reason: str | None  # answered | budget_exhausted
