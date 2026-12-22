# DevPilot

An agentic engineering platform that answers questions about software repositories with
evidence: every claim is backed by file and line citations that the system verifies against
what the agent actually read.

> **Status:** Iteration 1 is complete and deployed: web UI, API, agent and MCP server.
>
> **Demo:** [devpilot.venkatbuilds.tech](https://devpilot.venkatbuilds.tech). Sign in with any
> GitHub account; DevPilot only reads who you are.

![Live timeline](docs/screenshots/timeline.jpg)

## What it does

- Connect a public GitHub repository, pinned to a specific commit.
- Ask engineering questions ("Where is authentication handled?", "Why did this module change?").
- A LangGraph agent plans and investigates using read-only tools served by a real
  **Model Context Protocol (MCP)** server: repository metadata, file tree, file reading,
  code search, and commit history.
- Answers include citations (`path:start-end @ commit`), checked deterministically against the
  tool results of that run.
- A live execution timeline (plan, tool calls, answer) streamed over Server-Sent Events.
- Conversations and runs persist across sessions. A running question survives a page reload or a
  dropped connection, and can be cancelled.
- Citations link to GitHub at the pinned commit and exact lines. A citation whose lines the agent
  did not read in that run is shown as **unverified**.

| Answer with verified sources | Home |
|---|---|
| ![Answer](docs/screenshots/answer.jpg) | ![Home](docs/screenshots/home.jpg) |

Dark is the default; a switch in the header changes to light.

![Light theme](docs/screenshots/light.jpg)

## Architecture

```
Next.js ──fetch + SSE──► FastAPI (devpilot-api) ──► PostgreSQL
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
- [x] Web UI and deployment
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
key in `.env`, then restart with `docker compose up -d`. These commands assume `AUTH_MODE` is unset
(no sign-in).

```bash
curl -X POST http://127.0.0.1:8000/api/v1/conversations \
  -H "Content-Type: application/json" -d '{"repository_id": "<repository-id>"}'
curl -X POST http://127.0.0.1:8000/api/v1/conversations/<conversation-id>/messages \
  -H "Content-Type: application/json" -d '{"content": "How is escaping implemented?"}'
curl -N http://127.0.0.1:8000/api/v1/runs/<run-id>/events
```

The last command streams the plan, each tool call and the answer as it is written.

### Sign in with GitHub

Without `AUTH_MODE` there are no users and anyone who can reach the API may use it, so production
refuses to start that way. `AUTH_MODE=github` requires GitHub sign-in, limited to
`ALLOWED_GITHUB_IDS` unless `ALLOW_ANY_GITHUB_USER=true` lets any GitHub account in, and gives each
user their own conversations and limits. To try it locally,
create a GitHub OAuth App with the callback
`http://localhost:8000/api/v1/auth/github/callback`, fill in the sign-in settings from
[.env.example](.env.example), and open the web UI as `localhost`, not `127.0.0.1`. The design is in
[AUTH_DESIGN.md](docs/AUTH_DESIGN.md).

### Evaluation

Ten questions about a pinned repository, scored on citations, cost and latency. It calls the real
model, so it costs money, and the API must run without `AUTH_MODE`:

```bash
uv run --project backend python evals/run.py
```

Search has its own benchmark: 48 queries over three larger repositories, with no model and no cost.
It needs only the compose Postgres, and downloads the repositories from GitHub the first time. The
baseline and its limits are in [ADR-037](docs/DECISIONS.md).

```bash
uv run --project backend python evals/retrieval.py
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

### Web UI

On http://localhost:3000. When the API requires sign-in the page offers it and shows who is signed
in.

```bash
cd frontend
corepack pnpm install
corepack pnpm dev
```

The API address comes from `NEXT_PUBLIC_API_BASE_URL` (default `http://localhost:8000`). It is
public by nature, so never put a secret in a `NEXT_PUBLIC_` variable. `CORS_ALLOWED_ORIGINS` must
include the page's origin.

Logs and shutdown:

```bash
docker compose logs -f api
docker compose logs -f mcp
docker compose logs -f postgres
docker compose down        # add -v to wipe the database
```

## Deployment

Free tiers: Vercel (frontend), Render (API, with the MCP server inside it), Supabase (Postgres).
[render.yaml](render.yaml) defines the API service and [.env.production.example](.env.production.example)
lists the secrets to enter in the Render dashboard. Choices and trade-offs:
[ADR-028 to ADR-030](docs/DECISIONS.md).

Two settings depend on where it runs. `CORS_ALLOWED_ORIGINS` must list every origin the page is
served from, custom domains included. `TRUSTED_PROXY_COUNT` is 3 on Render; with 1 all visitors
share one rate limit.

## Known limitations

- Ingestion and runs are in-process tasks. A restart, deploy or free-tier spin-down ends them; the UI
  shows the run as interrupted and the question can be asked again.
- The first request after 15 idle minutes takes about a minute on Render's free tier.
- One API instance: the event notifier and the rate limit are in memory.
- The hosted demo is slow to load: an API read takes about a second and a tool call 1-2 s, against
  well under 0.1 s for a tool call locally. The likely cause is that the API and the
  database are in different regions.
- Access is by GitHub sign-in: an allowlist set by the operator, or any account when the operator
  sets `ALLOW_ANY_GITHUB_USER`. A user sees the repositories they connected, plus up to five trending ones that at least two different people connected in the last 30 days (counts only, no names).
- A verified citation means the cited lines were read in that run, not that they support the claim.
- `/mcp` on the hosted API is public and protected only by its bearer token.
- Search has no stemming or embeddings, and only text files up to the ingestion limits are indexed.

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

## License

[MIT](LICENSE)
