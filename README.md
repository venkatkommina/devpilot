# DevPilot

An agentic engineering platform that answers questions about software repositories with
evidence: every claim is backed by file and line citations that the system verifies against
what the agent actually read.

> **Status:** early development. The API, database, frontend skeleton and CI are set up; product
> features are next.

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

## Running locally

You need [uv](https://docs.astral.sh/uv/), Node.js 22 and Docker.

```bash
cp .env.example .env
docker compose up --build -d
docker compose exec api alembic upgrade head
```

The API runs on http://127.0.0.1:8000 (docs at `/docs`), with `/api/v1/health` and
`/api/v1/ready`. Postgres is exposed on port 5433.

Frontend, on http://localhost:3000:

```bash
cd frontend
corepack pnpm install
corepack pnpm dev
```

Logs and shutdown:

```bash
docker compose logs -f api
docker compose logs -f postgres
docker compose down        # add -v to wipe the database
```

## Development

Backend (from `backend/`):

```bash
uv sync
uv run ruff check .
uv run ruff format --check .
uv run mypy src
uv run pytest              # integration tests need the compose Postgres running
```

To run the API outside Docker with reload:

```bash
docker compose stop api
uv run uvicorn devpilot.api.app:create_app --factory --reload --no-access-log
```

Migrations:

```bash
uv run alembic upgrade head
uv run alembic revision -m "message"
```

Frontend (from `frontend/`):

```bash
corepack pnpm lint
corepack pnpm typecheck
corepack pnpm test
corepack pnpm build
```
