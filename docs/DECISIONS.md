# Architecture decision records

Append new decisions at the end. Format: context → decision → consequences. Superseded
decisions stay, marked as superseded.

---

## ADR-001 — One Python package with a `src/` layout
**Status:** accepted
**Context:** The original proposal had top-level `agents/`, `mcp/`, `integrations/`, `database/`
folders beside `apps/api`. A top-level `mcp/` folder can shadow the `mcp` SDK on import, and
code outside the API package is hard to package and import.
**Decision:** One package `devpilot` at `backend/src/devpilot` with `core`, `api`, `db`,
`services`, `github`, `mcp_server`, `agent`. Frontend in `frontend/`.
**Consequences:** One dependency set and one test suite; clear import paths; two entry points
(`devpilot-api`, `devpilot-mcp`) share code.

## ADR-002 — No generic repository-pattern layer
**Status:** accepted
**Context:** "Repository" already means GitHub repository in this domain. `AsyncSession` is
already a unit of work.
**Decision:** Data access lives in `services/` using SQLAlchemy directly.
**Consequences:** Less indirection; revisit only if query logic is duplicated across services.

## ADR-003 — Snapshots pinned to a commit SHA, file contents stored in Postgres
**Status:** accepted
**Context:** GitHub code search is heavily rate-limited, indexes only default branches, and
cannot search a given commit. Citations must stay valid as the repository changes.
**Decision:** On connect, resolve the ref to a SHA, download the tarball, and store text files
in `snapshot_files`. Tree, read and search tools use Postgres; commit tools use GitHub REST.
**Consequences:** Reproducible answers and citations; agent hot path independent of GitHub
limits; storage grows per snapshot (bounded by ingestion limits). This is lightweight ingestion
in Iteration 1; chunking and embeddings come in Iteration 2.

## ADR-004 — Search: `pg_trgm` plus full-text search before vectors
**Status:** accepted
**Context:** Postgres FTS tokenizes code identifiers poorly; vectors add cost and complexity.
**Decision:** Trigram similarity/substring for identifiers combined with FTS rank. pgvector and
hybrid retrieval in Iteration 2, measured against this baseline.
**Consequences:** No new infrastructure; Supabase supports both extensions.

## ADR-005 — MCP server as a separate service over Streamable HTTP
**Status:** accepted
**Context:** The agent must use real MCP, not function calls labelled as MCP. Options: direct
calls (rejected), in-memory transport (tests only), stdio subprocess per run (awkward to host),
separate HTTP service.
**Decision:** `devpilot-mcp` serves Streamable HTTP with bearer auth; also exposes stdio for
desktop clients. Fallback: mount the MCP ASGI app in the API at `/mcp` if hosting two services
is too costly — still real MCP over HTTP.
**Consequences:** A visible protocol boundary; the server works with Claude Code and MCP
Inspector; one extra deployed service.

## ADR-006 — Own thin MCP client on the official SDK; no adapter library
**Status:** accepted
**Context:** The `mcp` SDK moved to 2.x with a different client API than 1.x;
`langchain-mcp-adapters` has had import breakage across `mcp` versions and may be superseded
by LangChain's own MCP integration.
**Decision:** Write a small client (connect, list tools, convert schemas, inject repository
context, call, map errors). Pin `mcp` exactly. Verify the installed API before building on it.
**Consequences:** About 150 lines we own and understand; fewer breaking upgrades; enables
repository-context injection (ADR-010).

## ADR-007 — Single agent, custom LangGraph `StateGraph`
**Status:** accepted
**Decision:** Plan → agent ⇄ tools → synthesize → verify_citations. No multi-agent in
Iteration 1; compared in Iteration 4 using the eval set.
**Consequences:** Explicit, testable control flow; lower cost and latency.

## ADR-008 — No LangGraph checkpointer in Iteration 1
**Status:** accepted
**Context:** Checkpoints persist graph execution state; the product needs conversation and run
history, which our own tables already store.
**Decision:** Add `AsyncPostgresSaver` in Iteration 2 together with human-approval interrupts.
**Consequences:** One source of truth now; a crashed run is marked failed instead of resumed.

## ADR-009 — Runs detached from SSE; events persisted
**Status:** accepted
**Decision:** Runs execute in asyncio tasks started after the creating transaction commits.
Events are written to `run_events` and broadcast in-process; SSE replays from `Last-Event-ID`.
Database constraint: one active run per conversation. Startup sweeper fails orphaned work.
**Consequences:** Reconnect-safe streaming and an audit trail. Single API instance until
`LISTEN/NOTIFY` is added. No Redis/Celery until measurements justify a queue.

## ADR-010 — Containment over detection for prompt injection
**Status:** accepted
**Decision:** Read-only tools, no code execution, repository/SHA injected by the client,
delimited tool output, budgets, deterministic citation verification. Consequential tools only
with human approval (Iteration 3).
**Consequences:** An injected instruction can at worst waste budget or produce a wrong answer
with unverified citations; it cannot read other repositories or take actions.

## ADR-011 — LLM access through LangChain chat models, provider from environment
**Status:** accepted
**Context:** Anthropic and OpenAI must both be supported; LangGraph already depends on
`langchain-core`.
**Decision:** `init_chat_model` with `LLM_PROVIDER` / `LLM_MODEL` env vars; keys server-side.
**Consequences:** Normalized tool calling across providers without a custom abstraction.

## ADR-012 — Cost controls from Iteration 1
**Status:** accepted
**Decision:** Access-key header, per-IP rate limit, daily token budget, per-run caps, token
usage stored per run. User accounts (GitHub OAuth) in Iteration 2; they replaced the access key
(ADR-031).
**Consequences:** The public demo cannot run up unbounded LLM cost.

## ADR-013 — Evaluation starts in Iteration 1
**Status:** accepted
**Decision:** 10-question eval set on a pinned repository when the agent is built;
expanded to 30–50 in Iteration 4.
**Consequences:** Regressions during Iteration 1 are measurable; Iteration 2 retrieval changes can
be compared against a baseline.

## ADR-014 — Toolchain versions
**Status:** accepted
**Decision:** pnpm 10 (pnpm 12 doesn't start under Node 22's Corepack) and ESLint 9
(`eslint-config-next` doesn't support 10 yet). Postgres is published on 5433 to avoid a local
install, and URLs use `127.0.0.1` because `localhost` is slow on Windows.
**Consequences:** Move to ESLint 10 once the Next.js config supports it.

## ADR-015 — Standard-library logging, pure ASGI middleware
**Status:** accepted
**Decision:** JSON formatter on `logging` with a context variable for the request ID. Pure ASGI
middleware instead of `BaseHTTPMiddleware` so SSE responses aren't buffered later.
**Consequences:** No logging dependency.

## ADR-016 — Reconnecting a failed commit retries it in place
**Status:** accepted
**Context:** `UNIQUE(repository_id, commit_sha)` means one snapshot per commit. Returning a failed
one as "already exists" would make a transient GitHub error permanent.
**Decision:** `POST /repositories` moves a `failed` snapshot back to `pending` with a conditional
update and returns 202. Concurrency relies on the unique constraint (`ON CONFLICT DO NOTHING`)
and that conditional update, not on application locks.
**Consequences:** Retry needs no extra endpoint. A commit that can never ingest (too large) is
retried each time someone asks for it. Earlier error messages are not kept.

## ADR-017 — Unsafe paths fail the archive; unsupported entries are skipped
**Status:** accepted
**Context:** GitHub never produces absolute or `..` paths, but many ordinary repositories contain
symlinks and binaries.
**Decision:** A traversal or absolute path fails the whole ingestion. Links, device files,
binaries, oversized and vendored files are skipped and counted. Total uncompressed size is capped
on the decompressed stream, so headers and skipped files count too. Exceeding the file count fails
the ingestion rather than silently keeping a partial repository.
**Consequences:** Normal repositories ingest; a tampered archive is rejected entirely.

## ADR-018 — Full-text index covers the first 256K characters of a file
**Status:** accepted
**Context:** A `tsvector` is limited to 1 MB. A 512 KB file of hyphenated identifiers exceeds it,
which made the insert, and so the whole ingestion, fail.
**Decision:** Generate `search` from `left(content, 262144)`. The trigram index covers all content.
**Consequences:** Ranked full-text search misses words late in very large files; substring search
still finds them.

---

## ADR-019 — `mcp` 2.3.0, low-level server, stateless HTTP
**Status:** accepted
**Context:** 2.3.0 is the latest SDK. v2 replaced the v1 client and server APIs: handlers are
passed to `Server(on_list_tools=…, on_call_tool=…)`, `mcp.Client` wraps transport and session,
and the HTTP client is `httpx2`. The high-level `MCPServer` derives schemas from function
signatures and shapes errors itself. The SDK's bearer auth is built around an OAuth issuer.
**Decision:** Pin `mcp==2.3.0`. Use the low-level `Server` with Pydantic models for input and
output schemas. Serve Streamable HTTP statelessly with JSON responses. Check the bearer token in
a small ASGI middleware with a constant-time comparison.
**Consequences:** Full control of schemas and error shape; no sessions to expire or to pin to one
instance. One shared token, so no per-caller identity or scopes.

## ADR-020 — Repository metadata is fetched live, not stored
**Status:** accepted
**Context:** `get_repo_metadata` needs license, topics, stars and language sizes, which aren't in
the schema.
**Decision:** Fetch them from GitHub on each call instead of adding columns.
**Consequences:** No migration or re-ingestion, and values are current. They don't match the
pinned commit, the tool costs two API requests, and it fails when GitHub is unavailable. Store or
cache them if rate limits become a problem.

## ADR-021 — Commit details are limited to the pinned history
**Status:** accepted
**Context:** `get_commit_details` takes a SHA chosen by the model. GitHub serves any commit in the
fork network through a repository's URL, so a prompt-injected SHA could pull in content from a
fork or from after the snapshot.
**Decision:** Require the commit to be the snapshot commit or an ancestor of it, using the compare
API.
**Consequences:** One extra GitHub request per call. The injected `commit_sha` bounds everything
the model can read.

## ADR-022 — Tool errors are text content, not structured content
**Status:** accepted
**Context:** MCP Inspector validates `structuredContent` against the tool's `outputSchema` even
when `isError` is true, so a structured error was replaced by a schema failure and its code lost.
The Python SDK skips that check, so tests alone didn't show it.
**Decision:** Errors carry `{"error": {"code", "message"}}` as JSON text only.
**Consequences:** Works across clients; our client parses the text.

## ADR-023 — LangGraph and LangChain versions; three model providers
**Status:** accepted
**Context:** Anthropic and OpenAI were planned (ADR-011); Gemini is what this deployment has a key
for. LangChain 1.9 reports provider failures as `ModelError` subclasses with `is_retryable`.
**Decision:** Pin `langgraph==1.3.2`, `langchain==1.6.0`, `langchain-core==1.9.4`,
`langchain-anthropic==1.9.0`, `langchain-openai==1.8.8`, `langchain-google-genai==4.6.0`. Support
`anthropic`, `openai` and `google_genai`. Turn off the SDKs' own retries and retry in our
code, based on `is_retryable`.
**Consequences:** One retry policy for every provider. A fourth provider is a dependency, a key
setting and a literal. `langsmith` brings in `meteorjson`, Trail of Bits' fork of `orjson`.

## ADR-024 — Citations are parsed from the answer text
**Status:** accepted
**Context:** The answer should stream as it is written, and citations should be structured.
Structured output doesn't stream as readable text.
**Decision:** The model cites inline as `[path:start-end]`. Code parses the citations and checks
each against the line ranges `read_file` returned in the run.
**Consequences:** Plain streaming with any provider, and the model has no field in which to claim
a citation is verified. A citation written in another form is missed. Verification shows the lines
were read, not that they support the sentence.

## ADR-025 — An unreachable MCP server ends the run
**Status:** accepted
**Context:** Tool errors are useful to the model; an outage is not, and the model would spend
tokens retrying. The SDK wraps exceptions in `ExceptionGroup`, shows a dropped connection to the
caller as a cancellation, and reports a crashed tool and an HTTP 503 with the same code.
**Decision:** The client raises `McpUnavailableError` for transport failures, confirming
ambiguous ones by listing tools again, and unwraps the groups. The run fails with
`mcp_unavailable`.
**Consequences:** One extra request after a tool crash. No retry within a run.

## ADR-026 — Event order comes from a row lock; SSE always reads from the database
**Status:** accepted
**Context:** Replay followed by a live feed can drop or repeat events at the hand-over. Sequence
ids are assigned at insert, so concurrent writers can commit them out of order, and a reader
that has seen id 11 would never see id 10.
**Decision:** Every event write locks its run row first. The in-process notifier carries no data:
it wakes the reader, which selects events with `id > last_sent`. A run's final status, answer
message and terminal event are one transaction that only applies to an active run, so cancel,
timeout and completion can't both win.
**Consequences:** No duplicate or missed events by construction, and nothing is added after the
terminal event. Writes within one run are serialised. Moving to several instances only needs the
notifier replaced with `LISTEN/NOTIFY`.

## ADR-027 — Limits are in memory and per instance; client IP needs an explicit proxy count
**Status:** accepted
**Context:** `X-Forwarded-For` is set by the client unless a proxy appends to it, so trusting it
by default lets anyone avoid the rate limit.
**Decision:** Use the connecting address. `TRUSTED_PROXY_COUNT=n` takes the n-th entry from the
right. Uvicorn's own proxy header handling is off. The rate limit is a sliding window in memory;
the daily token budget is a sum over today's runs.
**Consequences:** Behind a proxy the count must be set, or all users share one limit. A restart
resets the rate limit. Concurrent runs can overshoot the daily budget by what they use after the
check.


---

## ADR-028 — The browser talks to the API directly; the access key lives in the tab
**Status:** access key superseded by ADR-031; the browser still calls the API directly
**Context:** The demo is gated by `X-DevPilot-Access-Key`, and `NEXT_PUBLIC_` variables are inlined
into the public bundle, so the key can't be configured in the frontend. A Next.js proxy that adds the
key would keep it server-side, but long SSE streams would then run through Vercel functions and
their time limits. `EventSource` can't send custom headers.
**Decision:** The visitor types the key into a gate. It is kept in `sessionStorage` (cleared when the
tab closes) and sent with each `fetch`. Event streams use `fetch` with a stream reader, our own parser
and `Last-Event-ID` resume. The API's CORS allows the Vercel origin and exposes `Retry-After`.
**Consequences:** No secret in any build artifact. A script that runs in the page could read the key,
which is why answers are rendered as sanitized markdown (no raw HTML, only http(s) and mailto links,
images not loaded). Reload keeps the key; a new tab asks again.

## ADR-029 — MCP runs inside the API process on single-service hosting
**Status:** accepted (uses the fallback in ADR-005)
**Context:** Render's free tier gives a service 512 MB and 750 instance hours a month, spins it down
after 15 idle minutes, and doesn't let free services receive private-network traffic. Two services
would exceed the free hours, need a public MCP URL, and a cold MCP service could use up a run's
120 s on its first tool call.
**Decision:** `MCP_EMBEDDED=true` mounts the same MCP ASGI app in the API, behind its own bearer
token, and the agent still connects to it over Streamable HTTP (`MCP_SERVER_URL` is the API's own
loopback address). Compose keeps the separate `mcp` service. `APP_ENV=production` refuses to start
without `DEVPILOT_ACCESS_KEY` (since ADR-031: without `AUTH_MODE=github`), and an embedded server
refuses to start without its token.
**Consequences:** One free service, one cold start. `/mcp` is reachable from the internet and is
protected only by the token, with no rate limit. Paths no API route claims return 401 without the
token. Tool code, auth and the protocol boundary are unchanged.

## ADR-030 — Hosting: Vercel, Render (Docker), Supabase session pooler
**Status:** accepted
**Context:** All three have a free tier. asyncpg uses prepared statements, which Supabase's
transaction pooler (port 6543) doesn't support, and Supabase's direct connection is IPv6-only on
the free plan.
**Decision:** Frontend on Vercel (Root Directory `frontend`). The API on Render from `render.yaml`
with the existing Dockerfile; the image's `start.sh` runs the migrations and then uvicorn, which is safe
with one instance. (A Docker Command override in the Render form was run as one program name, so
the command lives in the image instead.)
The database is Supabase through the session pooler (port 5432, user `postgres.<ref>`).
**Consequences:** A restart, deploy or free-tier spin-down loses in-flight ingestion and runs; the
startup sweeper marks them `orphaned` and the UI says so. The first request after 15 idle minutes
takes about a minute. Supabase pauses a free project after a week of inactivity. Uvicorn closes open
event streams 20 s after SIGTERM, inside Render's 30 s shutdown window.

Measured on the live service: `TRUSTED_PROXY_COUNT` must be 3. With 1 the address taken was one of
the proxies', so visitors shared a limit; with 3, ten requests with a different forged
`X-Forwarded-For` each were still counted as one client. An API read takes about 1.1 s while the
health check takes 0.2 s, most likely from database round trips between regions; moving the
database next to the API should reduce that.

## ADR-031 — GitHub sign-in handled by the API, with server-side sessions
**Status:** accepted (supersedes the access key of ADR-028)
**Context:** One shared access key shows everyone all data and can't be revoked per person. The
UI and API are on unrelated domains, so a session cookie would be third-party.
**Decision:** The API runs the GitHub OAuth web flow (OAuth App, no scopes, `state` and PKCE),
discards the token and keeps an opaque session in Postgres behind a `__Host-`, HTTP-only, `Lax`
cookie that lasts 7 days. The API moves to `devpilot-api.venkatbuilds.tech`. Unsafe requests need
a listed `Origin` and `X-DevPilot-CSRF`. An allowlist of numeric GitHub ids is checked on every
request. `AUTH_MODE` is `github` or `none` (local and tests).
**Consequences:** Sessions can be revoked and there is no signing key. Each request costs one
more query. The token exchange is the only call to `github.com`. Details in
[AUTH_DESIGN.md](AUTH_DESIGN.md).

## ADR-032 — Conversations are per user; ingested repositories are shared
**Status:** accepted
**Context:** Questions and answers are private to whoever asked. Repositories are public code, and
ingesting one per user would waste storage.
**Decision:** `conversations.user_id` is the only ownership column; messages, runs and events are
owned through it, and another user's id is a 404. Repositories and snapshots are shared. Existing
conversations go to the owner (migration `0004`); what is made without sign-in belongs to a
stand-in user with GitHub id 0. Budgets are 500,000 tokens per user per UTC day under a global
1,000,000, with at most 2 active runs per user.
**Consequences:** Allowed users can see which repositories others connected (narrowed by ADR-036). Usage is summed from
runs, so deleting conversations would need a separate usage record first.

## ADR-033 — UI colours are theme tokens; dark by default
**Status:** accepted
**Context:** The UI needed light and dark themes, dark even when the OS prefers light, without the
wrong theme showing on load.
**Decision:** Colours are CSS variables on `:root`, mapped into Tailwind with `@theme inline`; the
default Tailwind palette is removed, so components can only use tokens. The theme is a
`data-theme` attribute on `<html>`, set from `localStorage` by an inline script in `<head>`. No
theme library.
**Consequences:** A new colour is added as a token, in both themes. The OS preference is ignored.
If a Content-Security-Policy is added later, it must allow the script by hash or nonce (none is
sent today).

## ADR-034 — Sign-in can be opened to any GitHub account
**Status:** accepted (changes the allowlist of ADR-031)
**Context:** The live demo is a portfolio piece that recruiters should be able to try with their own
GitHub accounts, which an allowlist of ids makes impossible. Cost is already guarded by per-user
and global daily token budgets, a per-client rate limit and a cap on active runs.
**Decision:** A new setting `ALLOW_ANY_GITHUB_USER` (default false). When true, any GitHub account
may sign in and `ALLOWED_GITHUB_IDS` is not required. One method, `Settings.may_sign_in`, is used by
the sign-in callback and by the per-request session check. Sign-in is still GitHub only, with no
scopes, and `AUTH_MODE=github` is still required.
- *If a list is also set, it is ignored.* The alternative, "honour it", would make the setting do
  nothing, and "refuse to start" would force the owner to delete the ids to open the demo and
  retype them to close it. Ignoring it means rolling back is one variable. The ids are still
  checked to be numeric.
- *Closed is exactly as before:* the list is required, checked at sign-in and on every request.
- The flag is `sync: false` in `render.yaml` (a blueprint sync would otherwise write a value over
  the dashboard); unset means closed.

**What open sign-in exposes, and suggested settings** (not applied: the values in `render.yaml` and
Render stay as they are until the owner decides)
- *Cost.* A question costs about 25,000-38,000 tokens (recorded runs: 23,000-35,000 in and 2,000-3,000
  out). At 500,000 a user can ask roughly 13-20, and two of them use the whole 1,000,000 day, which
  locks out everyone else, a recruiter included. The recorded spend is $0.14-$0.50 a day for
  1,000,000 tokens (Haiku). Suggest `USER_DAILY_TOKEN_BUDGET=200000` (about 5-8 questions each) and
  `DAILY_TOKEN_BUDGET=2000000` (the code default; at most about $1 a day), so ten users can use
  their whole share. Both are in `render.yaml` with values, so change them there as well as in the
  dashboard. Also set a monthly spend limit on the Anthropic account: it is the only limit that
  doesn't depend on this code. Many accounts can still add up (each GitHub account is a new user), so
  the global budget stays the real ceiling.
- *Storage.* Anyone can connect any public repository, snapshots are never deleted, and the
  database is a Supabase free project (500 MB). The defaults allow a snapshot of up to 200 MB of
  text; the two repositories in the local database take 5.0 MB for 0.6 MB of text (8x, mostly the
  trigram and full-text indexes; two small repositories, so the ratio for a large one is not
  measured). The Render free instance has 512 MB of memory and ingestion holds the archive and the
  decoded files in memory. Suggest on Render: `INGEST_MAX_TARBALL_BYTES=20971520`,
  `INGEST_MAX_UNCOMPRESSED_BYTES=20971520`, `INGEST_MAX_FILES=3000`,
  `INGEST_MAX_FILE_BYTES=262144`. Repositories over those limits then fail with a clear message.
- *Cap on new repositories per user.* Not added. It needs to record who connected each snapshot
  (a migration and a column), and rules for reconnects and retries, and it still would not bound
  storage, since accounts are free. Follow-up, better value: refuse a new ingestion when the sum
  of `repository_snapshots.total_bytes` passes a configured ceiling (no schema change), with
  per-user counts only if abuse is seen. The rate limit (10 a minute per user) is the only limit on
  connecting today.
- *Who can see what others connected (ADR-032).* Accepted; narrowed by ADR-036, which lists only
  a user's own repositories and those connected by at least two people. The list shows owner, name,
  description and URL of public repositories; no data says who connected one, and conversations,
  questions and answers stay private. A visitor can learn that someone looked at a public
  repository, nothing more. The cost is that any GitHub user can add an entry everyone sees; if
  that is abused, a per-user view of the list is the fix.
- *Cutting off one account.* With a list you remove an id. With open sign-in there is no list:
  delete the user's row in `users` (their sessions go with it), but they can sign in again.
  A `BLOCKED_GITHUB_IDS` setting is a follow-up if it is needed.
- *Stored about a visitor:* numeric id and login, no email, no avatar, no token. No scopes.

**Consequences:** The demo can be shared as a link. The only things between a stranger and the
Anthropic bill are the budgets, the rate limit and the Anthropic account's own limit, so they must
be set before opening it. Turning the setting off ends every unlisted session at its next request.

## ADR-035 — The operator can be exempt from the daily token budgets
**Status:** accepted
**Context:** With open sign-in (ADR-034) strangers can use up the global daily budget or their own,
and the operator, who tests the live site, would be refused along with them.
**Decision:** `UNLIMITED_GITHUB_IDS`, a list of numeric GitHub ids (default empty). A listed user
is not checked against `USER_DAILY_TOKEN_BUDGET` or `DAILY_TOKEN_BUDGET` when starting a run. The
active-run cap and the rate limit still apply, because they protect the server rather than the
bill. The user's tokens still count toward the total others are held to.
**Consequences:** The listed user's spend is bounded only by those two limits and by the
Anthropic account's own limit, so list yourself only. Remove the id when testing is over.

## ADR-036 — Each user sees their own repositories, plus a short trending list
**Status:** accepted (narrows what ADR-032 and ADR-034 accepted about the shared list)
**Context:** With open sign-in (ADR-034) every signed-in visitor saw every repository anyone had
connected, and could add an entry for everyone else. Nothing recorded who connected what.
**Decision:** A table `repository_connections(user_id, repository_id, last_connected_at)`, one row
per user and repository (migration `0005`). A row is written, as an upsert, by `POST /repositories`
(also when the repository and snapshot already exist) and by `POST /conversations`, so using a
trending repository makes it yours. `GET /repositories` returns `items`, the user's own
repositories newest-used first (paged, no time limit), and `trending`, on the first page only.
Trending is the repositories the user has *not* connected, ranked by the number of distinct users
whose connection is in the last 30 days (tie: latest connection), and a repository is listed only
with at least 2 such users; the top 5 are returned, with `user_count` and never who. Repositories
and snapshots stay shared, and `GET /repositories/{id}` and `GET /snapshots/{id}` stay readable by
any signed-in user (ids are random UUIDs; conversations and the agent need them).
- *Why 5, 30 days, 2.* 5 keeps the home page short on a phone. 30 days keeps the list current
  without a repository dropping out after a quiet week. 2 is the smallest number that stops one
  stranger's choice being shown to everyone; a higher minimum would leave the list empty at the
  traffic a demo has. They are the named constants `TRENDING_SIZE`, `TRENDING_WINDOW` and
  `TRENDING_MIN_USERS` in `services/repositories.py`, not environment settings, since nothing
  needs them per deployment.
- *Backfill.* Every conversation becomes a connection for its owner, stamped with that user's
  latest conversation on the repository. The owner's migrated conversations (ADR-032) therefore
  make them the owner of those repositories. The stand-in user (GitHub id 0, no sign-in) is
  backfilled and recorded like anyone, but is never counted toward trending, since it is not a
  person.
- *Without sign-in* (`AUTH_MODE=none`) there is nobody to separate: every repository is "yours"
  and nothing trends.
- *Not closed by this:* two accounts can still connect the same repository to push it into
  everyone's trending list, and accounts are free. It needs coordination across two accounts and
  only shows a public repository's name; a per-repository block list is the follow-up if abused.
**Consequences:** A visitor no longer sees repositories connected by one person only, which
narrows the exposure ADR-034 accepted ("who can see what others connected"). With few users the
trending list is often empty, and the UI says so. An operator-pinned or featured list is a
follow-up, not part of this change. Repositories remain in storage whoever connected them.

## ADR-037 — Retrieval is benchmarked on its own, before embeddings
**Status:** accepted
**Context:** Hybrid retrieval is to be measured against today's search (ADR-004), but the agent
evaluation (ADR-013) can't show a gain: it already scores 100% file and line recall on a
47-file repository. It also costs money and varies between runs.
**Decision:** `evals/retrieval.py` calls the search behind `search_repository` directly, with no
language model, on 48 queries over three pinned repositories (celery, caddy, hono: Python, Go and
TypeScript, 553 to 861 files each). 30 are plain-language questions that name no identifier
(`concept`), 18 are an exact name whose definition is wanted (`identifier`).
- *Metric.* Recall@10: a match in the expected file within 10 lines of the expected lines is among
  the first 10. Any later search is scored the same way, on the lines the tool returns, so returning
  long chunks can't win by covering more. File recall@10 and mean reciprocal rank are also reported.
- *Split.* 30 queries are held out and 18 are for tuning. Tune on the second group only.
- *Rule for shipping hybrid search, set before any embedding exists.* On the held-out queries,
  overall recall@10 rises by at least 10 points and identifier recall@10 doesn't fall. Otherwise
  today's search stays and the result is recorded.
- *Storage.* The repositories go into their own local database, with the ingestion limits ADR-034
  suggests. The benchmark refuses a database on another machine.

**Baseline** (`evals/results/retrieval-lexical.json`; two runs gave identical scores)

| Held-out queries | Recall@10 | File recall@10 | MRR |
|---|---|---|---|
| All (30) | 50% | 60% | 0.18 |
| Concept (18) | 17% | 33% | 0.10 |
| Identifier (12) | 100% | 100% | 0.30 |

A search took 0.3 s at the median and 1.0 s at most, against a local database.

**Consequences:** Search changes can be measured for free and repeatably. Limits of the result: one
held-out query is 3 points, so only a large difference means anything; the questions and expected
lines were written by us from the source; and the agent writes its own queries, usually shorter than
these questions, so the concept score understates what it finds in practice. The agent evaluation
therefore still has to run before and after hybrid search goes live.

The three repositories take 34 MB in `snapshot_files` for 15.8 MB of text, 2.2 times. The 8 times in
ADR-034 came from two small repositories and is too high for larger ones.
