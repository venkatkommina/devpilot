# Database schema

PostgreSQL 17. Extensions: `pg_trgm` (baseline migration), `pgvector` later.
Status: **implemented** by migrations `0001` (`pg_trgm`), `0002` (the Iteration 1 tables), `0003`
(users, sessions and `conversations.user_id`), `0004` (every conversation has an owner) and `0005`
(`repository_connections`).
Models are in `backend/src/devpilot/db/models.py`.

Conventions: UUID primary keys (`gen_random_uuid()`) except `run_events.id` (`bigserial`);
`timestamptz` columns in UTC; `created_at`/`updated_at` default `now()`; enums as `text` with
`CHECK` constraints (easier to migrate than native Postgres enums).

## Relationships

```
repositories 1─* repository_snapshots 1─* snapshot_files
                        │1
                        *
                  conversations 1─* messages
                        │1             ▲
                        *              │ assistant message.run_id
                   agent_runs ─────────┘
                    1│    │1
                     *    *
             run_events  tool_calls
```

Sign-in adds `users 1─* sessions` and `users 1─* conversations`. `repository_connections` joins
`users` and `repositories` (many to many).

## Tables

### `users`
| Column | Type | Notes |
|---|---|---|
| id | uuid PK | |
| github_id | bigint | unique; the allowlist (if used) is checked against it. 0 is the stand-in `local` user that owns what is made without sign-in |
| login | text | updated at each sign-in |
| created_at, last_login_at | timestamptz | |

### `sessions`
| Column | Type | Notes |
|---|---|---|
| id | uuid PK | |
| user_id | uuid FK → users ON DELETE CASCADE | indexed |
| token_hash | bytea | unique; SHA-256 of the cookie value, which isn't stored |
| created_at, expires_at | timestamptz | expired rows are deleted at startup and at sign-in |

### `repositories`
| Column | Type | Notes |
|---|---|---|
| id | uuid PK | |
| owner, name | text | `UNIQUE(owner, name)` (stored lowercase) |
| default_branch | text | |
| description | text null | |
| html_url | text | |
| created_at, updated_at | timestamptz | |

### `repository_snapshots`
| Column | Type | Notes |
|---|---|---|
| id | uuid PK | |
| repository_id | uuid FK → repositories ON DELETE CASCADE | |
| commit_sha | char(40) | `UNIQUE(repository_id, commit_sha)` |
| ref | text | ref requested by the user |
| status | text | `pending, ingesting, ready, failed` |
| error | text null | |
| file_count, total_bytes | int null | |
| skipped_file_count | int null | binary, oversized, vendored, links and special files |
| created_at, ingested_at | timestamptz | |

Index: `(repository_id, status, ingested_at DESC)` for "latest ready snapshot".

### `snapshot_files`
| Column | Type | Notes |
|---|---|---|
| id | uuid PK | |
| snapshot_id | uuid FK ON DELETE CASCADE | `UNIQUE(snapshot_id, path)` |
| path | text | POSIX, relative, validated |
| language | text null | from extension |
| size_bytes, line_count | int | |
| content | text | UTF-8 text only |
| search | tsvector | `GENERATED ALWAYS AS (to_tsvector('simple', path \|\| ' ' \|\| left(content, 262144))) STORED` (ADR-018) |

Indexes: GIN on `search`; GIN `content gin_trgm_ops`; btree `(snapshot_id, path text_pattern_ops)`
for tree/prefix listing. Size is bounded by ingestion limits (`INGEST_MAX_*`).

### `repository_connections`
| Column | Type | Notes |
|---|---|---|
| user_id | uuid FK → users ON DELETE CASCADE | primary key with `repository_id` |
| repository_id | uuid FK → repositories ON DELETE CASCADE | |
| last_connected_at | timestamptz | `now()` at the first connection, refreshed by each later one |

Written by `POST /repositories` and `POST /conversations` (upsert). Migration `0005` backfills it
from `conversations`: one row per user and repository, stamped with the latest conversation.
Feeds the per-user list and the trending list (ADR-036); the stand-in user (`github_id` 0) is
stored but never counted as a person.

### `conversations`
| Column | Type | Notes |
|---|---|---|
| id | uuid PK | |
| user_id | uuid FK → users | owner; indexed `(user_id, created_at DESC, id DESC)` |
| repository_id | uuid FK | |
| snapshot_id | uuid FK | pinned at creation |
| title | text null | derived from the first question |
| created_at, updated_at | timestamptz | |

### `messages`
| Column | Type | Notes |
|---|---|---|
| id | uuid PK | |
| conversation_id | uuid FK ON DELETE CASCADE | index `(conversation_id, created_at)` |
| role | text | `user, assistant` |
| content | text | |
| citations | jsonb null | assistant only: `[{path, start_line, end_line, commit_sha, verified}]` |
| run_id | uuid FK null | assistant message → producing run |
| created_at | timestamptz | |

### `agent_runs`
| Column | Type | Notes |
|---|---|---|
| id | uuid PK | |
| conversation_id | uuid FK ON DELETE CASCADE | |
| user_message_id | uuid FK | |
| status | text | `queued, running, succeeded, failed, cancelled, timed_out` |
| provider, model | text | |
| input_tokens, output_tokens, tool_call_count | int default 0 | |
| idempotency_key | text null | `UNIQUE(conversation_id, idempotency_key)` |
| error_code, error_message | text null | |
| created_at, started_at, finished_at | timestamptz | |

Constraint: partial unique index `ON agent_runs(conversation_id) WHERE status IN ('queued','running')`
— at most one active run per conversation, enforced by the database, not application code.

### `run_events`
| Column | Type | Notes |
|---|---|---|
| id | bigserial PK | monotonically increasing; used as SSE `id` |
| run_id | uuid FK ON DELETE CASCADE | index `(run_id, id)` |
| type | text | see [API_CONTRACTS.md](API_CONTRACTS.md) |
| payload | jsonb | |
| created_at | timestamptz | |

### `tool_calls`
| Column | Type | Notes |
|---|---|---|
| id | uuid PK | |
| run_id | uuid FK ON DELETE CASCADE | |
| tool_name | text | |
| arguments | jsonb | |
| status | text | `running, succeeded, failed` |
| result_preview | text null | truncated |
| error_code | text null | |
| latency_ms | int null | |
| started_at, finished_at | timestamptz | |

`run_events` is the ordered stream for the UI; `tool_calls` is queryable for evaluation and analytics.

## Transaction boundaries

| Operation | Transaction |
|---|---|
| Connect repository | Call GitHub first; then upsert repository + insert (or re-queue) snapshot; commit; then start the ingestion task |
| Ingestion | Mark `ingesting` (commit); insert files in batches (one transaction per batch); mark `ready` (commit). On failure: delete partial files, mark `failed` |
| Submit question | Insert user message + run in **one** transaction; start task only after commit. With sign-in the user's row is locked first, so the active-run limit counts parallel requests |
| Sign-in | Call GitHub first; then upsert the user and insert the session |
| During a run | Each event/tool-call update is its own short transaction. No transaction is held across LLM or MCP calls |
| Finish run | Insert assistant message + set final run status and usage in one transaction |
| Startup sweeper | Before serving requests, fail all `queued/running` runs (`error_code=orphaned`) and `pending/ingesting` snapshots (`error` starts with `orphaned:`), deleting their partial files |

## Not in Iteration 1

Embeddings/chunks tables with pgvector (Iteration 2), LangGraph checkpoint tables (created by `AsyncPostgresSaver.setup()`
in Iteration 2), observability tables (Iteration 3).
