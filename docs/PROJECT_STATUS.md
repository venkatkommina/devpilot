# Project status

**Last updated:** 2026-12-11 (end of Session 1)
**Current phase:** Iteration 1 — Session 1 implemented; CI not yet run. Next: Session 2.
**Product feature development has NOT started.**

## What DevPilot is

An agentic engineering platform. Iteration 1: connect a public GitHub repository (pinned to a
commit), ask engineering questions, and get answers with verified file/line citations from a
LangGraph agent that uses read-only tools over a real MCP connection, with a live execution
timeline and persistent conversations. See [../README.md](../README.md) and
[ARCHITECTURE.md](ARCHITECTURE.md).

## What has been decided

Decisions are recorded in [DECISIONS.md](DECISIONS.md) (ADR-001 to ADR-015). Highlights:
- One Python package `devpilot` (`backend/src/devpilot`), two entry points: API and MCP server.
- Snapshots pinned to a commit SHA; file contents in Postgres; `pg_trgm` + FTS search.
- MCP server as a separate Streamable HTTP service; our own thin client on the official SDK.
- Single-agent custom LangGraph graph with deterministic citation verification; no checkpointer
  until Iteration 2.
- Runs detached from SSE; events persisted; one active run per conversation.

Contracts: [API_CONTRACTS.md](API_CONTRACTS.md), [MCP_CONTRACTS.md](MCP_CONTRACTS.md),
[DATABASE_SCHEMA.md](DATABASE_SCHEMA.md), [AGENT_DESIGN.md](AGENT_DESIGN.md).

## What exists

- `backend/`: FastAPI app (config, JSON logging, problem+json errors, health and readiness),
  async SQLAlchemy, Alembic with the `pg_trgm` migration, Dockerfile, tests.
- `docker-compose.yml`: Postgres 17 and the API.
- `frontend/`: Next.js, TypeScript, Tailwind, Vitest. Placeholder page only.
- `.github/workflows/ci.yml`.

Not built yet: domain tables, GitHub ingestion, product APIs, MCP, agent, UI.

Checked locally from a fresh clone: ruff, mypy, 27 backend tests, Compose startup, migrations
up and down, and frontend lint, typecheck, test and build all pass. CI has not run yet.

### Session 1 acceptance criteria
- [x] `uv sync`, `uv run ruff check`, `uv run ruff format --check`, `uv run mypy src`, `uv run pytest` pass in `backend/`.
- [x] Missing required settings fail at startup with a clear message (tested).
- [x] Every response has `X-Request-ID`; each request is logged as one JSON line (tested).
- [x] Unhandled errors return 500 problem+json without stack traces; validation errors return 422 problem+json (tested).
- [x] `/api/v1/health` → 200; `/api/v1/ready` → 200 with DB up, 503 with DB down (integration test against real Postgres).
- [x] `uv run alembic upgrade head` and `downgrade base` work against Compose Postgres.
- [x] `docker compose up --build` brings Postgres and API to healthy.
- [x] `pnpm lint`, `pnpm typecheck`, `pnpm test`, `pnpm build` pass in `frontend/`.
- [ ] CI workflow passes on the Session 1 branch.
- [x] README explains setup and running from a fresh clone; this file updated.

## Next task: Session 2 — Persistence, GitHub client, ingestion, core APIs

Scope in [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md#session-2--persistence-github-client-ingestion-core-apis).

- ORM models go in `devpilot/db/`; set `target_metadata` in `migrations/env.py`.
- Move `httpx` to runtime dependencies.

## Open items

| Item | Needed for |
|---|---|
| Push the branch and confirm CI passes | closing Session 1 |
| GitHub fine-grained token (read-only, public repos) | Session 2 |
| License | before public release |
| Anthropic and/or OpenAI API key | Session 4 |
| Supabase, Render, Vercel accounts | Session 5 |

## Session log

| Session | Date | Outcome |
|---|---|---|
| 0 | 2026-12-11 | Architecture and documentation. |
| 1 | 2026-12-11 | Backend, database, Docker, frontend skeleton, CI. |
