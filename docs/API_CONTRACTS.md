# API contracts

Base path: `/api/v1`. JSON bodies. IDs are UUIDs. Timestamps are ISO 8601 UTC.
Status: **implemented**. Update this file when a contract changes.

## Conventions

- **Errors** use RFC 9457 `application/problem+json`:
  ```json
  {"type": "/problems/run-already-active", "title": "Run already active",
   "status": 409, "detail": "Conversation 3f... already has a running agent run.",
   "instance": "/api/v1/conversations/3f.../messages", "request_id": "b1c2..."}
  ```
- **Request ID:** every response carries `X-Request-ID`. A client-supplied value is echoed if it
  is 1–128 characters of `A-Z a-z 0-9 . _ -`; otherwise a new one is generated.
- **Validation errors** are 422 with `type: "/problems/validation-error"` and an `errors` list of
  `{loc, msg, type}`. Submitted values are not echoed.
- **Pagination:** cursor-based, newest first. `?limit=20&cursor=<opaque>` (`limit` 1–100) →
  `{"items": [...], "next_cursor": "..." | null}`. A malformed cursor is 400 `/problems/invalid-cursor`.
- **CORS:** allowed origins come from `CORS_ALLOWED_ORIGINS` (`*` is refused), with credentials
  allowed. Methods `GET` and `POST`; request headers `Content-Type`, `Idempotency-Key`,
  `Last-Event-ID`, `X-Request-ID`, `X-DevPilot-CSRF`. `X-Request-ID` and
  `Retry-After` are exposed to browsers.
- **Auth:** set by `AUTH_MODE`, `none` when unset; `/health` and `/ready` never need it.

  | Mode | Every other endpoint needs |
  |---|---|
  | `none` | nothing. Refused when `APP_ENV=production` |
  | `github` | a session cookie, else 401 `/problems/not-signed-in` |

- **CSRF** (`github` mode): every `POST` needs an `Origin` listed in `CORS_ALLOWED_ORIGINS` and
  `X-DevPilot-CSRF: 1`, else 403 `/problems/csrf-rejected`.
- **Ownership** (`github` mode): conversations and their messages, runs and events belong to the
  user who created them. Another user's id is a 404, the same as a missing one, and lists only
  return your own. Repositories and snapshots are shared, but the repository list is per user
  (see `GET /repositories`).
- **Rate limiting:** `POST /repositories` and `POST /conversations/{id}/messages` share a limit of
  `RATE_LIMIT_PER_MINUTE` (default 10) per signed-in user, or per client IP without sign-in.
  `/auth/github/*` has its own limit of the same size per IP. Over it → 429
  `/problems/rate-limited` with `Retry-After`. The IP is the connecting address, or, with
  `TRUSTED_PROXY_COUNT=n`, the n-th entry from the right of `X-Forwarded-For`.

## Sign-in

These routes exist only in `github` mode. The cookie is `__Host-devpilot_session` in production
and `devpilot_session` elsewhere; `HttpOnly`, `SameSite=Lax`, valid for `SESSION_TTL_DAYS` (7)
from sign-in.

| Method | Path | Response |
|---|---|---|
| GET | `/auth/github/login?next=/path` | 302 to GitHub. `next` must be a path on the web app, else `/` |
| GET | `/auth/github/callback` | 303 to `WEB_APP_URL` + `next`, with the session cookie |
| GET | `/auth/me` | 200 `{"id", "login"}`; 401 `/problems/not-signed-in` |
| POST | `/auth/logout` | 204, also without a session. Needs the CSRF headers |

A sign-in that fails goes to `WEB_APP_URL/?auth_error=` with `expired` (no matching sign-in in
progress), `not_allowed` (not in `ALLOWED_GITHUB_IDS`; never sent when `ALLOW_ANY_GITHUB_USER` is on) or
`github_error`.

## Health

| Method | Path | Response |
|---|---|---|
| GET | `/health` | 200 `{"status": "ok"}` — process is alive |
| GET | `/ready` | 200 `{"status": "ready", "checks": {"database": "ok"}}`; 503 if a dependency fails |

The 503 is problem+json with `type: "/problems/not-ready"` and
`"checks": {"database": "unavailable"}`.

## Repositories

### `POST /repositories`
Request: `{"url": "https://github.com/owner/name", "ref": "main"}` (`ref` optional: branch, tag
or SHA; defaults to the default branch). A trailing `/` or `.git` on the URL is accepted.
`owner` and `name` are returned lowercase.

- 202 — snapshot queued: either new, or a previously `failed` one being retried.
- 200 — a `pending`, `ingesting` or `ready` snapshot for the resolved SHA already exists.

| Status | `type` | When |
|---|---|---|
| 400 | `/problems/invalid-repository-url` | not `https://github.com/{owner}/{name}` |
| 400 | `/problems/invalid-ref` | not a valid git ref name |
| 404 | `/problems/github-repository-not-found` | repository missing or private |
| 404 | `/problems/ref-not-found` | ref missing |
| 422 | `/problems/validation-error` | body does not match the schema |
| 502 | `/problems/github-error` | GitHub unreachable, failing or rejecting the token |
| 502 | `/problems/github-rate-limited` | GitHub rate limit; `Retry-After` when known |

```json
{
  "repository": {"id": "…", "owner": "owner", "name": "name", "default_branch": "main",
                 "description": "…", "html_url": "https://github.com/owner/name"},
  "snapshot": {"id": "…", "commit_sha": "a1b2…", "ref": "main", "status": "pending",
               "file_count": null, "error": null, "created_at": "…", "ingested_at": null}
}
```

### `GET /repositories`
The signed-in user's own repositories (those they connected, or started a conversation about),
most recently used first, paginated as usual, plus a short trending list (ADR-036):
```json
{"items": [{"id": "…", "owner": "…", "name": "…", "default_branch": "main",
            "description": "…", "html_url": "…"}],
 "next_cursor": null,
 "trending": [{"id": "…", "owner": "…", "name": "…", "default_branch": "main",
               "description": "…", "html_url": "…", "user_count": 3}]}
```
`trending` is only filled on the first page (no `cursor`); later pages return `[]`. It holds up to 5
repositories the user has not connected, ranked by how many distinct users connected them in the
last 30 days (tie: latest connection), and only those with at least 2 such users. `user_count`
is a count; nobody is named. Without sign-in (`AUTH_MODE=none`) `items` is every repository and
`trending` is empty. `POST /repositories` and `POST /conversations` add the repository to the
user's list, and doing so again changes nothing.

### `GET /repositories/{id}` · `GET /snapshots/{id}`
Detail, readable by any signed-in user whether or not it is in their list. Repository detail includes `latest_snapshot` (the most recently
created, whatever its status, or `null`). Snapshot statuses: `pending | ingesting | ready | failed`.
A `failed` snapshot has a human-readable `error`; one interrupted by a restart starts with
`orphaned:`. Missing IDs are 404.

## Conversations

### `POST /conversations`
Request: `{"repository_id": "…"}`. Pins the latest `ready` snapshot.
201 → `{"id", "repository_id", "snapshot_id", "commit_sha", "title": null, "created_at"}`.
404 `/problems/repository-not-found`; 409 `/problems/no-ready-snapshot` if the repository has no
ready snapshot.

### `GET /conversations?repository_id=…&cursor=…`
Paginated, newest first. `repository_id` is optional. Items have the same shape as the
`POST /conversations` response.

### `GET /conversations/{id}`
Conversation (including `created_at`) plus messages in order. `run_id` and `citations` are
`null` on user messages. `latest_run` is the conversation's most recent run
(`{id, status, error_code, error_message}`) or `null`; a client that finds it `queued` or `running`
reattaches to `/runs/{id}/events`. 404 `/problems/conversation-not-found`.
```json
{"id": "…", "repository_id": "…", "snapshot_id": "…", "commit_sha": "…", "title": "…",
 "messages": [
   {"id": "…", "role": "user", "content": "Where is auth handled?", "created_at": "…"},
   {"id": "…", "role": "assistant", "content": "…", "run_id": "…",
    "citations": [{"path": "src/auth.py", "start_line": 10, "end_line": 42,
                   "commit_sha": "a1b2…", "verified": true}],
    "created_at": "…"}]}
```

### `POST /conversations/{id}/messages`
Headers: `Idempotency-Key: <client uuid>` (recommended, 1–128 chars).
Request: `{"content": "…"}` (1–4000 chars, not blank).
202 → `{"message": {...user message...}, "run": {"id": "…", "status": "queued"}}`. The run
executes in the background. The first question becomes the conversation's title.

Repeating a request with the same idempotency key in the same conversation returns 202 with the
original message and run (`status` is the run's current one) and starts nothing, even if the
content differs.

| Status | `type` | When |
|---|---|---|
| 404 | `/problems/conversation-not-found` | |
| 409 | `/problems/run-already-active` | the conversation has a queued or running run |
| 429 | `/problems/rate-limited` | per-user or per-IP limit |
| 429 | `/problems/daily-budget-exhausted` | tokens used by today's runs (UTC) reached `DAILY_TOKEN_BUDGET`; `Retry-After` is the time to midnight UTC |
| 429 | `/problems/user-budget-exhausted` | your runs today reached `USER_DAILY_TOKEN_BUDGET` (`github` mode); same `Retry-After` |
| 429 | `/problems/too-many-active-runs` | you have `MAX_ACTIVE_RUNS_PER_USER` runs queued or running (`github` mode) |
| 503 | `/problems/llm-not-configured` | no model or API key configured |

## Runs

### `GET /runs/{id}`
```json
{"id": "…", "conversation_id": "…", "status": "running", "provider": "anthropic",
 "model": "…", "input_tokens": 1200, "output_tokens": 300, "tool_call_count": 4,
 "error_code": null, "error_message": null, "started_at": "…", "finished_at": null,
 "tool_calls": [{"id": "…", "tool_name": "read_file", "status": "succeeded", "latency_ms": 85}]}
```
Statuses: `queued | running | succeeded | failed | cancelled | timed_out`. 404
`/problems/run-not-found`.

`error_code` is one of `cancelled`, `timeout`, `llm_error`, `llm_rate_limited`, `llm_auth_error`,
`mcp_unavailable`, `internal_error`, `interrupted` (server shut down) or `orphaned` (server
crashed).

### `POST /runs/{id}/cancel`
202 → run object, already `cancelled`. 409 `/problems/run-already-finished`.

### `GET /runs/{id}/events` (Server-Sent Events)

- `Content-Type: text/event-stream`. Supports `Last-Event-ID` header (or `?after=<id>`; the
  header wins).
- Replays persisted events with id greater than `Last-Event-ID`, then streams live events. Each
  event is delivered once, in id order. Ids are not consecutive within a run.
- Comment heartbeat (`: ping`) after 15 s without an event. Stream closes after a terminal event,
  or at once if the client already has it.
- Disconnecting has no effect on the run.
- Browser clients use `fetch` streaming, so that resuming can send `Last-Event-ID`. With sign-in
  the request needs `credentials: "include"`. A stream already open when the session ends runs on
  until the run does.

Frame format:
```
id: 1042
event: tool.completed
data: {"run_id": "…", "tool_call_id": "…", "tool_name": "read_file", "latency_ms": 85, "summary": "src/auth.py lines 1-120"}
```

Every payload also has `run_id`.

| Event | Payload |
|---|---|
| `run.started` | `{model}` |
| `plan.created` | `{steps: [string]}` |
| `tool.started` | `{tool_call_id, tool_name, arguments}` |
| `tool.completed` | `{tool_call_id, tool_name, latency_ms, summary}` |
| `tool.failed` | `{tool_call_id, tool_name, error_code, message}` |
| `answer.delta` | `{text}` |
| `answer.completed` | `{message_id, content, citations: [...]}` |
| `run.completed` | `{status: "succeeded", input_tokens, output_tokens, tool_call_count}` |
| `run.failed` | `{status: "failed" \| "cancelled" \| "timed_out", error_code, message}` |
