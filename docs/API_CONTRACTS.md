# API contracts (Iteration 1)

Base path: `/api/v1`. JSON bodies. IDs are UUIDs. Timestamps are ISO 8601 UTC.
Status: error format, request IDs and health endpoints are **implemented** (Session 1);
everything else is **planned**. Update this file when a contract changes.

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
- **Pagination:** cursor-based. `?limit=20&cursor=<opaque>` → `{"items": [...], "next_cursor": "..." | null}`.
- **Auth (Iteration 1):** `X-DevPilot-Access-Key` header on all endpoints except health, when
  `DEVPILOT_ACCESS_KEY` is set. Missing/invalid → 401.
- **Rate limiting:** 429 with `Retry-After`.

## Health

| Method | Path | Response |
|---|---|---|
| GET | `/health` | 200 `{"status": "ok"}` — process is alive |
| GET | `/ready` | 200 `{"status": "ready", "checks": {"database": "ok"}}`; 503 if a dependency fails |

The 503 is problem+json with `type: "/problems/not-ready"` and
`"checks": {"database": "unavailable"}`.

## Repositories

### `POST /repositories`
Request: `{"url": "https://github.com/owner/name", "ref": "main"}` (`ref` optional).

- 202 — new snapshot created and queued.
- 200 — snapshot for the resolved SHA already exists (idempotent).
- 400 invalid URL · 404 repository not found or private · 422 validation · 502 GitHub error.

```json
{
  "repository": {"id": "…", "owner": "owner", "name": "name", "default_branch": "main",
                 "description": "…", "html_url": "https://github.com/owner/name"},
  "snapshot": {"id": "…", "commit_sha": "a1b2…", "ref": "main", "status": "pending",
               "file_count": null, "error": null, "created_at": "…", "ingested_at": null}
}
```

### `GET /repositories` · `GET /repositories/{id}` · `GET /snapshots/{id}`
List (paginated) / detail. Repository detail includes `latest_snapshot`. Snapshot statuses:
`pending | ingesting | ready | failed`.

## Conversations

### `POST /conversations`
Request: `{"repository_id": "…"}`. Pins the latest `ready` snapshot.
201 → `{"id", "repository_id", "snapshot_id", "commit_sha", "title": null, "created_at"}`.
409 if the repository has no ready snapshot.

### `GET /conversations?repository_id=…&cursor=…`
Paginated, newest first.

### `GET /conversations/{id}`
Conversation plus messages in order:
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
Headers: `Idempotency-Key: <client uuid>` (recommended).
Request: `{"content": "…"}` (1–4000 chars).
202 → `{"message": {...user message...}, "run": {"id": "…", "status": "queued"}}`.
Same idempotency key → the original response. 409 if a run is already active.

## Runs

### `GET /runs/{id}`
```json
{"id": "…", "conversation_id": "…", "status": "running", "provider": "anthropic",
 "model": "…", "input_tokens": 1200, "output_tokens": 300, "tool_call_count": 4,
 "error_code": null, "error_message": null, "started_at": "…", "finished_at": null,
 "tool_calls": [{"id": "…", "tool_name": "read_file", "status": "succeeded", "latency_ms": 85}]}
```
Statuses: `queued | running | succeeded | failed | cancelled | timed_out`.

### `POST /runs/{id}/cancel`
202 → run object. 409 if the run is already finished.

### `GET /runs/{id}/events` (Server-Sent Events)

- `Content-Type: text/event-stream`. Supports `Last-Event-ID` header (or `?after=<id>`).
- Replays persisted events with id greater than `Last-Event-ID`, then streams live events.
- Comment heartbeat (`: ping`) every 15 s. Stream closes after a terminal event.
- Browser clients use `fetch` streaming (EventSource cannot send the access-key header).

Frame format:
```
id: 1042
event: tool.completed
data: {"run_id": "…", "tool_call_id": "…", "tool_name": "read_file", "latency_ms": 85, "summary": "src/auth.py lines 1-120"}
```

| Event | Payload |
|---|---|
| `run.started` | `{run_id, model}` |
| `plan.created` | `{steps: [string]}` |
| `tool.started` | `{tool_call_id, tool_name, arguments}` |
| `tool.completed` | `{tool_call_id, tool_name, latency_ms, summary}` |
| `tool.failed` | `{tool_call_id, tool_name, error_code, message}` |
| `answer.delta` | `{text}` |
| `answer.completed` | `{message_id, content, citations: [...]}` |
| `run.completed` | `{status: "succeeded", input_tokens, output_tokens, tool_call_count}` |
| `run.failed` | `{status: "failed" \| "cancelled" \| "timed_out", error_code, message}` |
