# DevPilot

An agentic engineering platform that answers questions about software repositories with
evidence: every claim is backed by file and line citations that the system verifies against
what the agent actually read.

> **Status:** architecture and planning complete; **feature development has not started.**
> See [docs/PROJECT_STATUS.md](docs/PROJECT_STATUS.md).

## What it will do (Iteration 1 goals)

- Connect a public GitHub repository, pinned to a specific commit.
- Ask engineering questions ("Where is authentication handled?", "Why did this module change?").
- A LangGraph agent plans and investigates using read-only tools served by a real
  **Model Context Protocol (MCP)** server: repository metadata, file tree, file reading,
  code search, and commit history.
- Answers include citations (`path:start-end @ commit`), checked deterministically against the
  tool results of that run.
- A live execution timeline (plan, tool calls, answer) streamed over Server-Sent Events.
- Conversations and runs persist across sessions.

Later iterations add hybrid retrieval (pgvector), human approval with checkpointing, incident
investigation over logs/metrics/deployments, and an evaluation and observability suite. See
[docs/IMPLEMENTATION_PLAN.md](docs/IMPLEMENTATION_PLAN.md).

## Architecture

```
Next.js ──REST/SSE──► FastAPI (devpilot-api) ──► PostgreSQL
                          │  LangGraph agent ──► LLM (Anthropic / OpenAI)
                          │        │
                          │   MCP client ──Streamable HTTP──► devpilot-mcp (read-only tools)
                          │                                        ├─► PostgreSQL (snapshot files)
                          └─► GitHub REST (ingestion)              └─► GitHub REST (commits)
```

Details: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Stack

Python 3.13 · uv · FastAPI · SQLAlchemy 2.0 (async) · Alembic · PostgreSQL · LangGraph ·
MCP Python SDK · Next.js · TypeScript · Tailwind · Docker Compose · GitHub Actions.

## Documentation

| Document | Contents |
|---|---|
| [PROJECT_STATUS.md](docs/PROJECT_STATUS.md) | Current phase, next task, acceptance criteria |
| [ARCHITECTURE.md](docs/ARCHITECTURE.md) | Components, data flow, security, reliability |
| [IMPLEMENTATION_PLAN.md](docs/IMPLEMENTATION_PLAN.md) | Iterations and session-by-session plan |
| [API_CONTRACTS.md](docs/API_CONTRACTS.md) | REST and SSE contracts |
| [MCP_CONTRACTS.md](docs/MCP_CONTRACTS.md) | MCP tool schemas |
| [DATABASE_SCHEMA.md](docs/DATABASE_SCHEMA.md) | Tables, constraints, transactions |
| [AGENT_DESIGN.md](docs/AGENT_DESIGN.md) | LangGraph state and workflow |
| [DECISIONS.md](docs/DECISIONS.md) | Architecture decision records |

## Prerequisites

| Tool | Needed by | Install (Windows) |
|---|---|---|
| Git | now | installed |
| Python 3.13 | Session 1 | managed by uv |
| uv | Session 1 | `winget install --id=astral-sh.uv -e` |
| Node.js 22 LTS | Session 1 | installed |
| pnpm | Session 1 | `corepack enable pnpm` |
| Docker Desktop | Session 1 | installed |
| GitHub CLI (logged in) | pushing | `gh auth login` |
| GitHub fine-grained PAT (read-only, public repos) | Session 2 | GitHub settings |
| Anthropic and/or OpenAI API key | Session 4 | provider console |
| Supabase, Render, Vercel accounts | Session 5 | — |

Copy `.env.example` to `.env` and fill in values locally. Never commit `.env`.

Setup and run commands will be added in Session 1.
