# Architecture

Scope: Iteration 1 (codebase intelligence). Later iterations extend this design; see the
[roadmap](../README.md#roadmap). Rationale for each choice: [DECISIONS.md](DECISIONS.md).

## Components

```
 Browser (Next.js on Vercel)
   │ REST (JSON)                      ▲ SSE: run events (resumable, Last-Event-ID)
   ▼                                  │
┌──────────────────────── devpilot-api (FastAPI) ─────────────────────────┐
│ routers → services ──► PostgreSQL (system of record)                     │
│              │                                                           │
│              ├─ IngestionService ── GitHub REST (tarball @ SHA, metadata) │
│              │     (background task, DB-tracked status)                  │
│              └─ RunService ── spawns asyncio task ──► LangGraph agent    │
│                                   │  emits events → run_events table +   │
│                                   │  in-process broadcaster → SSE        │
│                                   ▼                                      │
│                    LLM provider (Anthropic / OpenAI / Gemini, via env)   │
│                                   │ tool calls                           │
│                    DevPilot MCP client (official SDK)                    │
└───────────────────────────────────┼──────────────────────────────────────┘
                                    │ MCP over Streamable HTTP (bearer token)
┌───────────────────────────────────▼─── devpilot-mcp (MCP server) ────────┐
│ read-only tools: metadata, tree, read_file, search  ──► PostgreSQL        │
│                  commit history / details           ──► GitHub REST       │
└──────────────────────────────────────────────────────────────────────────┘
   The same server also runs over stdio for Claude Desktop / Claude Code / MCP Inspector.
```

| Component | Responsibility |
|---|---|
| `devpilot-api` | REST + SSE API, ingestion jobs, conversation/run lifecycle, agent execution |
| `devpilot-mcp` | MCP server exposing read-only repository tools |
| PostgreSQL | Repositories, snapshots, file contents + search indexes, conversations, runs, events |
| Next.js frontend | Repository connect, chat, execution timeline, citation viewer |

Both Python services are one package (`devpilot`) with two entry points, sharing models and config.

## Repository layout

```
devpilot/
├── README.md, .env.example, .gitignore, .gitattributes, .editorconfig
├── docker-compose.yml
├── .github/workflows/ci.yml
├── backend/
│   ├── pyproject.toml, uv.lock, alembic.ini, Dockerfile
│   ├── migrations/
│   ├── src/devpilot/
│   │   ├── core/        config, logging, errors
│   │   ├── api/         app factory, routers, schemas, SSE
│   │   ├── db/          engine/session, ORM models
│   │   ├── services/    ingestion, conversations, runs
│   │   ├── github/      REST client, tarball reader
│   │   ├── mcp_server/  MCP server and tool implementations
│   │   └── agent/       graph, nodes, state, prompts, mcp_client, llm factory
│   └── tests/{unit,integration}
├── frontend/
├── evals/
└── docs/
```

Folders are created only when there is code to put in them.

Naming notes:
- No top-level `mcp/` folder or `devpilot/mcp/` package: it would be confused with (or, outside
  a `src/` layout, shadow) the `mcp` SDK.
- No "repository pattern" layer: "repository" means GitHub repository in this domain, and
  `AsyncSession` is already the unit of work. Data access lives in `services/`.

## Main flows

### Connect a repository
1. `POST /repositories {url, ref?}` validates the URL (`github.com/{owner}/{name}` only).
2. Resolve `ref` (default branch if omitted) to a commit SHA via GitHub REST.
3. Upsert `repositories`; create `repository_snapshots(status=pending)` unless one exists for
   that SHA (idempotent; a `failed` one is re-queued). Commit. Return 202, or 200 if nothing was
   queued.
4. Background task: stream the tarball for that SHA, read it in memory, filter files, insert
   `snapshot_files` in batches, set `status=ready` (or `failed` with an error).

### Ask a question
1. `POST /conversations/{id}/messages` inserts the user message and an `agent_runs(status=queued)`
   row in **one transaction**. The partial unique index rejects a second active run (409).
2. After commit, an asyncio task runs the LangGraph agent.
3. Each step appends a `run_events` row (short transaction) and publishes it to an in-process
   broadcaster.
4. `GET /runs/{id}/events` replays persisted events after `Last-Event-ID`, then streams live
   events. Disconnecting does not stop the run.
5. On completion the assistant message (with verified citations) and final run status are
   written in one transaction.

## Concurrency and failure handling

| Situation | Handling |
|---|---|
| Client disconnects from SSE | Run continues; client resumes with `Last-Event-ID` |
| Duplicate submit | `Idempotency-Key` → same run returned |
| Second question while running | Partial unique index → 409 |
| Tool error | Returned to the LLM as a tool error message; agent may recover |
| LLM 429/5xx | Retry with backoff (2 retries), then run fails with `error_code` |
| MCP server unreachable | Run fails with `mcp_unavailable` |
| Run too long | `asyncio.timeout(AGENT_RUN_TIMEOUT_SECONDS)` → `timed_out` |
| User cancels | Task cancelled cooperatively → `cancelled` |
| Process crash | Startup sweeper marks orphaned `queued/running` runs and `pending/ingesting` snapshots as failed |
| Tool budget exhausted | Agent is forced to answer with the evidence it has |

Known limitation: the SSE broadcaster is in-process, so the API runs as a **single instance**.
Scaling out would use Postgres `LISTEN/NOTIFY` (events are already persisted).

Background work uses asyncio tasks in the API process, not a queue. This is acceptable for
Iteration 1 volumes; the trigger for a real queue is documented in [DECISIONS.md](DECISIONS.md).

## Security

Threat model: repositories are untrusted input, the public demo spends real LLM money, and the
answers are rendered in a browser.

- **Prompt injection.** Contained by design rather than detected: only read-only tools; no code
  execution; the MCP client injects `repository` and `commit_sha` so the model cannot target
  another repository; tool output is delimited as data in prompts; per-run tool budgets. No
  consequential tools exist until human approval gating (Iteration 3).
- **Tarball handling.** Read in memory with `tarfile`; never extracted to disk. Reject absolute
  paths and `..` segments (the whole archive fails); never read symlinks, hardlinks or device
  files. Enforce compressed and uncompressed size limits and a file count. Skip binary,
  oversized and vendored files.
- **SSRF.** Only URLs matching `https://github.com/{owner}/{name}`; outbound calls only to
  `api.github.com` (and GitHub's codeload redirect for tarballs). The one exception is the
  sign-in token exchange with `github.com/login/oauth/access_token`.
- **XSS.** Answers may quote repository content; the frontend renders sanitized markdown with raw
  HTML disabled.
- **Secrets.** LLM keys, GitHub token and MCP token are server-side environment variables only.
  The GitHub token is fine-grained, read-only, public repositories only. Logs redact secrets and
  `Authorization` headers.
- **Who can use it.** GitHub sign-in with an allowlist (or open to any account when
  `ALLOW_ANY_GITHUB_USER` is on), server-side sessions, CSRF checks and
  per-user conversations ([AUTH_DESIGN.md](AUTH_DESIGN.md)). `AUTH_MODE=none` drops all of that
  for local use; production refuses it.
- **Cost and abuse.** Rate limit, global and per-user daily token budgets, a cap on active runs
  per user, per-run tool-call and time caps, token usage recorded per run.
- **MCP server.** Requires a bearer token over HTTP; not intended to be public.
- **Privacy.** Commit author emails are not stored or shown.

## Observability (Iteration 1)

Structured JSON logs with `request_id`, `run_id`, `tool_name`, latency and token counts. Run and
tool-call tables double as an audit trail and the evaluation data source. OpenTelemetry and
Langfuse are Iteration 4.

## Deployment

```
Vercel (Next.js, static client)  --fetch + SSE, session cookie-->  Render: devpilot-api (Docker)
                                                                       |- REST, SSE, agent
                                                                       |- /mcp (bearer token), same process
                                                                       '--> Supabase Postgres (session pooler)
```

[render.yaml](../render.yaml) defines the API service; secrets are `sync: false` and entered in the
Render dashboard (template: [.env.production.example](../.env.production.example)). The browser
calls the API directly, so the API's CORS lists the page's origins. MCP is mounted in the API
(`MCP_EMBEDDED`, [ADR-029](DECISIONS.md)); Compose still runs it as a separate service. On Render
`TRUSTED_PROXY_COUNT=3` selects the client address from `X-Forwarded-For`
([ADR-027](DECISIONS.md), [ADR-030](DECISIONS.md)). The free plan spins down after 15 idle
minutes (cold start about a minute) and a restart ends in-flight work; the sweeper marks it
`orphaned`.
