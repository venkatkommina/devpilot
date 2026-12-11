# Project status

**Last updated:** 2026-12-11 (end of Session 0)
**Current phase:** Iteration 1 — between Session 0 (done) and Session 1 (not started)
**Feature development has NOT started.** There is no application code in this repository.

## What DevPilot is

An agentic engineering platform. Iteration 1: connect a public GitHub repository (pinned to a
commit), ask engineering questions, and get answers with verified file/line citations from a
LangGraph agent that uses read-only tools over a real MCP connection, with a live execution
timeline and persistent conversations. See [../README.md](../README.md) and
[ARCHITECTURE.md](ARCHITECTURE.md).

## What has been decided

All Session 0 decisions are in [DECISIONS.md](DECISIONS.md) (ADR-001 to ADR-013). Highlights:
- One Python package `devpilot` (`backend/src/devpilot`), two entry points: API and MCP server.
- Snapshots pinned to a commit SHA; file contents in Postgres; `pg_trgm` + FTS search.
- MCP server as a separate Streamable HTTP service; our own thin client on the official SDK.
- Single-agent custom LangGraph graph with deterministic citation verification; no checkpointer
  until Iteration 2.
- Runs detached from SSE; events persisted; one active run per conversation.

Contracts: [API_CONTRACTS.md](API_CONTRACTS.md), [MCP_CONTRACTS.md](MCP_CONTRACTS.md),
[DATABASE_SCHEMA.md](DATABASE_SCHEMA.md), [AGENT_DESIGN.md](AGENT_DESIGN.md).

## What has been bootstrapped (Session 0)

Documentation and repository config only:
`CLAUDE.md`, `README.md`, `.gitignore`, `.gitattributes`, `.editorconfig`, `.env.example`, and
`docs/` (`ARCHITECTURE`, `IMPLEMENTATION_PLAN`, `API_CONTRACTS`, `MCP_CONTRACTS`,
`DATABASE_SCHEMA`, `AGENT_DESIGN`, `DECISIONS`, `PROJECT_STATUS`).

## What has NOT been implemented

Everything else: no backend project, FastAPI app, database models or migrations, GitHub client,
MCP server or client, LangGraph agent, frontend, Docker Compose, or CI. No dependencies are
installed.

## Next task: Session 1 — Foundation and infrastructure

Branch: `session-1/foundation`. Full table in [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md#session-1--foundation-and-infrastructure).

Scope: backend uv project and tooling; settings; JSON logging with request IDs; problem+json
errors; FastAPI app factory with `/api/v1/health` and `/api/v1/ready`; async DB engine; Alembic
with a baseline migration enabling `pg_trgm`; Dockerfile and Docker Compose (Postgres + API);
Next.js scaffold with no features; GitHub Actions CI; README setup instructions.

Out of scope: domain tables, GitHub, MCP, agent, UI features.

### Session 1 acceptance criteria
- [ ] `uv sync`, `uv run ruff check`, `uv run ruff format --check`, `uv run mypy src`, `uv run pytest` pass in `backend/`.
- [ ] Missing required settings fail at startup with a clear message (tested).
- [ ] Every response has `X-Request-ID`; each request is logged as one JSON line (tested).
- [ ] Unhandled errors return 500 problem+json without stack traces; validation errors return 422 problem+json (tested).
- [ ] `/api/v1/health` → 200; `/api/v1/ready` → 200 with DB up, 503 with DB down (integration test against real Postgres).
- [ ] `uv run alembic upgrade head` and `downgrade base` work against Compose Postgres.
- [ ] `docker compose up --build` brings Postgres and API to healthy.
- [ ] `pnpm lint`, `pnpm typecheck`, `pnpm test`, `pnpm build` pass in `frontend/`.
- [ ] CI workflow passes on the Session 1 branch.
- [ ] README explains setup and running from a fresh clone; this file updated.

## Outstanding setup and blockers

| Item | Needed for | Status |
|---|---|---|
| Install uv (`winget install --id=astral-sh.uv -e`) | Session 1 | **missing** |
| Enable pnpm (`corepack enable pnpm`) | Session 1 | **missing** |
| Docker Desktop running | Session 1 | installed (27.4) |
| `gh auth login` | pushing to GitHub | **not logged in** |
| GitHub repository URL | first push | **pending from owner** |
| License choice | before public release | **pending from owner** |
| GitHub fine-grained PAT (read-only, public repos) | Session 2 | not needed yet |
| Anthropic and/or OpenAI API key | Session 4 | not needed yet |
| Supabase, Render, Vercel accounts | Session 5 | not needed yet |

## Session log

| Session | Date | Outcome |
|---|---|---|
| 0 | 2026-12-11 | Architecture review approved; documentation bootstrap created. No code. |
