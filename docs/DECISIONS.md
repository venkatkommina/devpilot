# Architecture decision records

Append new decisions at the end. Format: context → decision → consequences. Superseded
decisions stay, marked as superseded.

---

## ADR-001 — One Python package with a `src/` layout
**Status:** accepted (Session 0)
**Context:** The original proposal had top-level `agents/`, `mcp/`, `integrations/`, `database/`
folders beside `apps/api`. A top-level `mcp/` folder can shadow the `mcp` SDK on import, and
code outside the API package is hard to package and import.
**Decision:** One package `devpilot` at `backend/src/devpilot` with `core`, `api`, `db`,
`services`, `github`, `mcp_server`, `agent`. Frontend in `frontend/`.
**Consequences:** One dependency set and one test suite; clear import paths; two entry points
(`devpilot-api`, `devpilot-mcp`) share code.

## ADR-002 — No generic repository-pattern layer
**Status:** accepted (Session 0)
**Context:** "Repository" already means GitHub repository in this domain. `AsyncSession` is
already a unit of work.
**Decision:** Data access lives in `services/` using SQLAlchemy directly.
**Consequences:** Less indirection; revisit only if query logic is duplicated across services.

## ADR-003 — Snapshots pinned to a commit SHA, file contents stored in Postgres
**Status:** accepted (Session 0)
**Context:** GitHub code search is heavily rate-limited, indexes only default branches, and
cannot search a given commit. Citations must stay valid as the repository changes.
**Decision:** On connect, resolve the ref to a SHA, download the tarball, and store text files
in `snapshot_files`. Tree, read and search tools use Postgres; commit tools use GitHub REST.
**Consequences:** Reproducible answers and citations; agent hot path independent of GitHub
limits; storage grows per snapshot (bounded by ingestion limits). This is lightweight ingestion
in Iteration 1; chunking and embeddings come in Iteration 2.

## ADR-004 — Search: `pg_trgm` plus full-text search before vectors
**Status:** accepted (Session 0)
**Context:** Postgres FTS tokenizes code identifiers poorly; vectors add cost and complexity.
**Decision:** Trigram similarity/substring for identifiers combined with FTS rank. pgvector and
hybrid retrieval in Iteration 2, measured against this baseline.
**Consequences:** No new infrastructure; Supabase supports both extensions.

## ADR-005 — MCP server as a separate service over Streamable HTTP
**Status:** accepted (Session 0)
**Context:** The agent must use real MCP, not function calls labelled as MCP. Options: direct
calls (rejected), in-memory transport (tests only), stdio subprocess per run (awkward to host),
separate HTTP service.
**Decision:** `devpilot-mcp` serves Streamable HTTP with bearer auth; also exposes stdio for
desktop clients. Fallback: mount the MCP ASGI app in the API at `/mcp` if hosting two services
is too costly — still real MCP over HTTP.
**Consequences:** A visible protocol boundary; the server works with Claude Code and MCP
Inspector; one extra deployed service.

## ADR-006 — Own thin MCP client on the official SDK; no adapter library
**Status:** accepted (Session 0)
**Context:** The `mcp` SDK moved to 2.x with a different client API than 1.x;
`langchain-mcp-adapters` has had import breakage across `mcp` versions and may be superseded
by LangChain's own MCP integration.
**Decision:** Write a small client (connect, list tools, convert schemas, inject repository
context, call, map errors). Pin `mcp` exactly. Verify the installed API in Session 3.
**Consequences:** About 150 lines we own and understand; fewer breaking upgrades; enables
repository-context injection (ADR-010).

## ADR-007 — Single agent, custom LangGraph `StateGraph`
**Status:** accepted (Session 0)
**Decision:** Plan → agent ⇄ tools → synthesize → verify_citations. No multi-agent in
Iteration 1; compared in Iteration 4 using the eval set.
**Consequences:** Explicit, testable control flow; lower cost and latency.

## ADR-008 — No LangGraph checkpointer in Iteration 1
**Status:** accepted (Session 0)
**Context:** Checkpoints persist graph execution state; the product needs conversation and run
history, which our own tables already store.
**Decision:** Add `AsyncPostgresSaver` in Iteration 2 together with human-approval interrupts.
**Consequences:** One source of truth now; a crashed run is marked failed instead of resumed.

## ADR-009 — Runs detached from SSE; events persisted
**Status:** accepted (Session 0)
**Decision:** Runs execute in asyncio tasks started after the creating transaction commits.
Events are written to `run_events` and broadcast in-process; SSE replays from `Last-Event-ID`.
Database constraint: one active run per conversation. Startup sweeper fails orphaned work.
**Consequences:** Reconnect-safe streaming and an audit trail. Single API instance until
`LISTEN/NOTIFY` is added. No Redis/Celery until measurements justify a queue.

## ADR-010 — Containment over detection for prompt injection
**Status:** accepted (Session 0)
**Decision:** Read-only tools, no code execution, repository/SHA injected by the client,
delimited tool output, budgets, deterministic citation verification. Consequential tools only
with human approval (Iteration 3).
**Consequences:** An injected instruction can at worst waste budget or produce a wrong answer
with unverified citations; it cannot read other repositories or take actions.

## ADR-011 — LLM access through LangChain chat models, provider from environment
**Status:** accepted (Session 0)
**Context:** Anthropic and OpenAI must both be supported; LangGraph already depends on
`langchain-core`.
**Decision:** `init_chat_model` with `LLM_PROVIDER` / `LLM_MODEL` env vars; keys server-side.
**Consequences:** Normalized tool calling across providers without a custom abstraction.

## ADR-012 — Cost controls from Iteration 1
**Status:** accepted (Session 0)
**Decision:** Access-key header, per-IP rate limit, daily token budget, per-run caps, token
usage stored per run. User accounts (GitHub OAuth) in Iteration 2.
**Consequences:** The public demo cannot run up unbounded LLM cost.

## ADR-013 — Evaluation starts in Iteration 1
**Status:** accepted (Session 0)
**Decision:** 10-question eval set on a pinned repository in Session 4; expanded to 30–50 in
Iteration 4.
**Consequences:** Regressions in Sessions 4–5 are measurable; Iteration 2 retrieval changes can
be compared against a baseline.

## ADR-014 — Toolchain versions
**Status:** accepted (Session 1)
**Decision:** pnpm 10 (pnpm 12 doesn't start under Node 22's Corepack) and ESLint 9
(`eslint-config-next` doesn't support 10 yet). Postgres is published on 5433 to avoid a local
install, and URLs use `127.0.0.1` because `localhost` is slow on Windows.
**Consequences:** Move to ESLint 10 once the Next.js config supports it.

## ADR-015 — Standard-library logging, pure ASGI middleware
**Status:** accepted (Session 1)
**Decision:** JSON formatter on `logging` with a context variable for the request ID. Pure ASGI
middleware instead of `BaseHTTPMiddleware` so SSE responses aren't buffered later.
**Consequences:** No logging dependency.
