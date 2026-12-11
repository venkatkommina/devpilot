# Implementation plan

Each session is one focused Claude Code session on its own branch (`session-N/<topic>`). A session
implements only its own scope and ends by updating [PROJECT_STATUS.md](PROJECT_STATUS.md).

## Iteration 1 — Codebase intelligence (deployable)

### Session 0 — Architecture and bootstrap ✅
Architecture review, documentation, repository bootstrap. No code.

### Session 1 — Foundation and infrastructure

| # | Task | Acceptance criteria |
|---|---|---|
| 1 | Backend uv project: `backend/pyproject.toml`, `src/devpilot` package, Python 3.13 pinned, ruff + mypy (strict) + pytest + pytest-asyncio configured | `uv sync` succeeds; `uv run ruff check`, `uv run ruff format --check`, `uv run mypy src`, `uv run pytest` all pass |
| 2 | `core/config.py` with pydantic-settings, reading `.env` | Missing required setting fails at startup with a clear message (unit test) |
| 3 | `core/logging.py` JSON logging; request-ID middleware | Each request logs one line with `request_id`, method, path, status, latency; `X-Request-ID` on every response (test) |
| 4 | `core/errors.py` problem+json handlers | Unhandled exception → 500 problem+json, no stack trace in body; validation error → 422 problem+json (tests) |
| 5 | `api/` app factory, `/api/v1/health`, `/api/v1/ready` | `/health` 200; `/ready` 200 with DB up, 503 with DB down (integration test) |
| 6 | `db/` async engine + session dependency; Alembic configured for async; baseline migration enabling `pg_trgm` | `uv run alembic upgrade head` succeeds on Compose Postgres; `downgrade base` works |
| 7 | `backend/Dockerfile` (multi-stage, non-root) and `docker-compose.yml` (postgres:17 with healthcheck, api) | `docker compose up --build` → api healthy, `/ready` returns 200 |
| 8 | Frontend scaffold in `frontend/`: Next.js App Router, TypeScript strict, Tailwind, ESLint, Vitest, one trivial page — no features | `pnpm lint`, `pnpm typecheck`, `pnpm test`, `pnpm build` pass |
| 9 | `.github/workflows/ci.yml`: backend job (ruff, mypy, pytest with Postgres service) and frontend job | Workflow passes on the session branch |
| 10 | README setup/run section; PROJECT_STATUS update | A fresh clone can be run following README alone |

Out of scope for Session 1: domain tables, GitHub, MCP, agent, UI features.

### Session 2 — Persistence, GitHub client, ingestion, core APIs
- Alembic migration for all Iteration 1 tables ([DATABASE_SCHEMA.md](DATABASE_SCHEMA.md)).
- GitHub REST client (httpx, retries, rate-limit handling) and safe in-memory tarball reader.
- Ingestion service + background task + startup sweeper.
- Endpoints: repositories, snapshots, conversations (no messages/runs yet).
- Tests: tarball safety cases (path traversal, symlinks, size limits), idempotent connect,
  ingestion success/failure with respx-mocked GitHub.

### Session 3 — MCP server and client
- `mcp_server/`: six tools per [MCP_CONTRACTS.md](MCP_CONTRACTS.md), Streamable HTTP + stdio
  entry points, bearer auth; add `mcp` service to Compose.
- `agent/mcp_client.py`: thin client — connect, list tools, convert schemas, inject repository
  context, call tools, map errors.
- Contract tests through a real MCP session; manual check with MCP Inspector and Claude Code.
- Record the pinned SDK version and API notes in DECISIONS.md.

### Session 4 — LangGraph agent, runs, SSE
- Graph per [AGENT_DESIGN.md](AGENT_DESIGN.md); LLM factory (`LLM_PROVIDER`, `LLM_MODEL`).
- Message submission, run lifecycle, cancellation, budgets, run events, resumable SSE.
- Access key, rate limiting, daily token budget.
- Graph tests with fake LLM; `evals/` dataset (10 questions) and runner; one manual eval run
  with real results recorded.

### Session 5 — Frontend, integration, deployment
- UI: connect repository (ingestion status), conversation list, chat, live timeline (plan,
  tool calls), answer with citation links to GitHub at the pinned SHA. Sanitized markdown.
- Deploy: Supabase (migrations), Render (api, mcp), Vercel (web). Smoke test in production.
- README: screenshots, architecture, demo link, known limitations.

**Iteration 1 is done when:** a deployed user can connect a public repository, ask a question,
watch the agent's tool calls live, and receive an answer whose citations are verified and link
to the exact lines on GitHub; conversations persist; CI is green.

## Iteration 2 — Advanced codebase intelligence
Language-aware chunking (tree-sitter), embeddings in pgvector, hybrid retrieval (trigram/FTS +
vector, reciprocal rank fusion), optional reranker, `semantic_search` MCP tool, LangGraph
`AsyncPostgresSaver` with human-approval interrupts, GitHub OAuth and per-user data. Extend
evals to measure retrieval quality before/after.

## Iteration 3 — Incident investigation
Instrumented sample service, structured logs/metrics/deployment records, Observability MCP
server, incident workflow correlating logs, metrics, deployments, commits and code; hypotheses
with evidence; human approval before any consequential action.

## Iteration 4 — Evaluation and production engineering
Eval set of 30–50 tasks; metrics for task completion, tool selection, retrieval quality,
hallucination (unverified citations), latency and cost; single- vs multi-agent comparison;
OpenTelemetry + Langfuse; model routing, prompt caching; reliability and concurrency hardening
(e.g. moving background work to a queue if measurements justify it).
