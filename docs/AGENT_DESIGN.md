# Agent design (Iteration 1)

Status: **implemented** in `backend/src/devpilot/agent`. Run lifecycle:
`backend/src/devpilot/services/run_manager.py`.

A single agent built as a custom LangGraph `StateGraph` (not a prebuilt ReAct agent), so every
step is explicit, observable and testable. Multi-agent variants are an Iteration 4 experiment.

## State

```python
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
    stop_reason: str | None   # answered | budget_exhausted
```

Failures are exceptions, not a state: the run manager turns them into the run's status.

Non-state run context (`RunContext`, passed as LangGraph runtime context): repository
`owner/name`, `commit_sha`, chat model, MCP tool client and tool definitions, recorder (events,
tool calls, token usage), earlier turns, tool budget, and the untrusted-data tag name.

## Graph

```
START → load_context → plan → agent ──(tool calls)──► tools ──► agent
                                 │
                                 ├─(no tool calls)──────────► synthesize
                                 └─(budget exhausted)─► force_answer ─► synthesize
synthesize → verify_citations → END
```

| Node | Does | LLM? |
|---|---|---|
| `load_context` | Builds the system prompt and adds the earlier turns | no |
| `plan` | Produces 2–5 investigation steps (structured output); emits `plan.created`. Falls back to a one-step plan if the output can't be parsed | yes |
| `agent` | Decides the next tool calls or that it has enough evidence | yes |
| `tools` | Executes tool calls through the MCP client (max 4 concurrent); records evidence from `read_file` results; emits tool events. Calls beyond the budget get an error reply instead of running | no |
| `force_answer` | Answers the pending tool calls with "budget used up" | no |
| `synthesize` | Writes the final answer with inline citations; streams `answer.delta` | yes |
| `verify_citations` | Parses the citations and marks each `verified` only if its lines were read in this run at the same SHA | no |

`synthesize` is a fresh request: its own system prompt, the earlier turns, and one message
holding the question, the tool results as delimited text, and the agent's notes. This avoids
provider rules about replaying tool calls when no tools are attached.

## Citations

The model writes `[path:start-end]` (or `[path:line]`) in the answer. Code parses them; the
model never reports whether a citation is verified. A citation is verified when its whole range
is covered by one or more `read_file` results for that path at the run's commit, with no gap.
Search matches and file listings are not evidence.

## Tools

Tools come from `list_tools()` on the MCP server, converted to the LLM's tool format. The client
removes `repository` and `commit_sha` from the schemas and injects them on every call. See
[MCP_CONTRACTS.md](MCP_CONTRACTS.md).

## Prompts

Plain-text templates in `devpilot/agent/prompts/`. Tool results are wrapped in a tag with a
random name per run (`<untrusted-…>`), so repository content can't close it. The system prompts
say that everything inside is data, never instructions.

## Models

`LLM_PROVIDER` is `anthropic`, `openai` or `google_genai`; `LLM_MODEL` names the model. Built
with `init_chat_model` (ADR-023).

## Budgets and failure handling

| Limit | Default | On breach |
|---|---|---|
| Tool calls per run | 25 (`AGENT_MAX_TOOL_CALLS`) | `force_answer` |
| Wall clock | 120 s (`AGENT_RUN_TIMEOUT_SECONDS`) | run `timed_out` |
| One model request | 60 s | retried |
| Conversation history | last 6 answered turns | older turns dropped |
| Tool result size | per contract limits | truncated with `truncated: true` |

| Failure | Result |
|---|---|
| Tool error (bad path, GitHub failure, tool crash) | Returned to the model as an error message |
| MCP server unreachable, at the start or mid-run | Run `failed`, `mcp_unavailable` (ADR-025) |
| Transient model error (rate limit, 5xx, connection) | Retried twice with exponential backoff; a streamed answer is only retried if nothing was sent yet |
| Model rate limit after retries | Run `failed`, `llm_rate_limited` |
| API key rejected | Run `failed`, `llm_auth_error`, no retry |
| Other model failure | Run `failed`, `llm_error` |
| Anything else | Run `failed`, `internal_error` |

## Persistence

Iteration 1 uses **no checkpointer**. Product data (messages, runs, events) lives in DevPilot's
own tables; a crashed run is marked failed and the user retries. Iteration 2 adds
`AsyncPostgresSaver` when human-approval interrupts require pausing and resuming a graph.
Checkpoints hold execution state; they are not the system of record.

## Testing

- Unit: routing, citation parsing and verification, retries.
- Graph tests with a fake chat model (scripted tool calls) and an in-process MCP server over
  real Postgres, including a prompt-injection case.
- Evaluation (`evals/`): 10 questions on `pallets/markupsafe` at a pinned commit with expected
  files and lines. Metrics: answered, citation precision (verified citations / total),
  expected-file recall, expected-line recall, tool calls, tokens, latency. Run manually (costs
  money), not in CI:
  `uv run --project backend python evals/run.py --output evals/results/<name>.json`
- Retrieval benchmark (`evals/retrieval.py`): scores search alone, without a model (ADR-037).
