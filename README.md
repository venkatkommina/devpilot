# DevPilot

An agentic engineering platform that answers questions about software repositories with
evidence: every claim is backed by file and line citations that the system verifies against
what the agent actually read.

> **Status:** early development. Public repositories can be connected, and questions about them
> answered with verified citations through the API. The web UI is next.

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

## Architecture

```
Next.js ──REST/SSE──► FastAPI (devpilot-api) ──► PostgreSQL
                          │  LangGraph agent ──► LLM (Anthropic / OpenAI / Gemini)
                          │        │
                          │   MCP client ──Streamable HTTP──► devpilot-mcp (read-only tools)
                          │                                        ├─► PostgreSQL (snapshot files)
                          └─► GitHub REST (ingestion)              └─► GitHub REST (commits)
```

Details: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Stack

Python 3.13 · uv · FastAPI · SQLAlchemy 2.0 (async) · Alembic · PostgreSQL · LangGraph ·
MCP Python SDK · Next.js · TypeScript · Tailwind · Docker Compose · GitHub Actions.

## Roadmap

- [x] Foundation: API skeleton, PostgreSQL and migrations, Docker Compose, frontend skeleton, CI
- [x] Repository ingestion from GitHub and core APIs
- [x] MCP server with read-only repository tools
- [x] LangGraph agent with streamed runs and verified citations
- [ ] Web UI and deployment
- [ ] Hybrid retrieval with pgvector, human approval with checkpointing, GitHub sign-in
- [ ] Incident investigation over logs, metrics and deployments
- [ ] Larger evaluation set and observability

## Documentation

| Document | Contents |
|---|---|
| [ARCHITECTURE.md](docs/ARCHITECTURE.md) | Components, data flow, security, reliability |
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

Set `GITHUB_TOKEN` in `.env` (a fine-grained, read-only token for public repositories). Without it
GitHub allows only 60 requests an hour.

The API runs on http://127.0.0.1:8000 (docs at `/docs`), with `/api/v1/health` and
`/api/v1/ready`. Postgres is exposed on port 5433.

Connect a repository, then check its snapshot until the status is `ready`:

```bash
curl -X POST http://127.0.0.1:8000/api/v1/repositories \
  -H "Content-Type: application/json" \
  -d '{"url": "https://github.com/pallets/markupsafe"}'
curl http://127.0.0.1:8000/api/v1/snapshots/<snapshot-id>
```

### Asking a question

Set `LLM_PROVIDER` (`anthropic`, `openai` or `google_genai`), `LLM_MODEL` and that provider's API
key in `.env`, then restart with `docker compose up -d`. If `DEVPILOT_ACCESS_KEY` is set, add
`-H "X-DevPilot-Access-Key: <key>"` to every request.

```bash
curl -X POST http://127.0.0.1:8000/api/v1/conversations \
  -H "Content-Type: application/json" -d '{"repository_id": "<repository-id>"}'
curl -X POST http://127.0.0.1:8000/api/v1/conversations/<conversation-id>/messages \
  -H "Content-Type: application/json" -d '{"content": "How is escaping implemented?"}'
curl -N http://127.0.0.1:8000/api/v1/runs/<run-id>/events
```

The last command streams the plan, each tool call and the answer as it is written.

### Evaluation

Ten questions about a pinned repository, scored on citations, cost and latency. It calls the real
model, so it costs money:

```bash
uv run --project backend python evals/run.py
```

### MCP server

Compose also starts the MCP server at http://127.0.0.1:8001/mcp (Streamable HTTP). Requests need
`Authorization: Bearer <MCP_SERVER_TOKEN>`. Its tools are described in
[MCP_CONTRACTS.md](docs/MCP_CONTRACTS.md).

It also runs over stdio, for local MCP clients. To add it to Claude Code, from the repository root:

```bash
claude mcp add devpilot -- uv run --directory "$PWD/backend" devpilot-mcp --stdio
```

Or explore it with MCP Inspector:

```bash
npx @modelcontextprotocol/inspector uv run --directory backend devpilot-mcp --stdio
```

Frontend, on http://localhost:3000:

```bash
cd frontend
corepack pnpm install
corepack pnpm dev
```

Logs and shutdown:

```bash
docker compose logs -f api
docker compose logs -f mcp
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
