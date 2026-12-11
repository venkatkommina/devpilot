# MCP tool contracts (Iteration 1)

Status: **implemented** in `backend/src/devpilot/mcp_server`. Client:
`backend/src/devpilot/agent/mcp_client.py`.

## Server

- Name: `devpilot`. Built with the official `mcp` Python SDK, pinned to `2.3.0` (ADR-019).
- Transports: Streamable HTTP at `/mcp` (used by the agent; `Authorization: Bearer <MCP_SERVER_TOKEN>`,
  stateless, JSON responses), and stdio (`devpilot-mcp --stdio`, for Claude Code, Claude Desktop
  and MCP Inspector). `GET /health` needs no token.
- All tools are **read-only** and declare both `inputSchema` and `outputSchema`; successful
  results are returned as structured content (and the same JSON as text).

## Common parameters

Every tool accepts:

| Field | Type | Notes |
|---|---|---|
| `repository` | string `owner/name` | Required; case-insensitive |
| `commit_sha` | string (40 hex) | Optional; defaults to the latest `ready` snapshot |

Unknown arguments are rejected.

The DevPilot agent's MCP client **injects these two fields** from the run context and removes
them from the tool schemas shown to the LLM. The model cannot choose another repository.
External MCP clients pass them explicitly.

## Errors

Tool failures return `isError: true` with this JSON as **text content**, and no structured
content, because some clients validate structured content against `outputSchema` even for errors
(ADR-022):
```json
{"error": {"code": "NOT_FOUND", "message": "File 'src/x.py' not found at a1b2c3d."}}
```

| Code | When |
|---|---|
| `INVALID_ARGUMENT` | Arguments don't match the input schema, unsafe path, range outside the file |
| `NOT_FOUND` | Repository, snapshot, file, directory or commit doesn't exist |
| `SNAPSHOT_NOT_READY` | The snapshot is pending, ingesting or failed |
| `RATE_LIMITED` | GitHub rate limit |
| `UPSTREAM_ERROR` | Any other GitHub failure |
| `LIMIT_EXCEEDED` | More than 400 lines requested, or a search hit the 3 s statement timeout |

An unknown tool and an unexpected server failure are JSON-RPC errors. The latter always says
`Internal server error`; details go only to the server log.

## Tools

### `get_repo_metadata`
Input: common parameters only. `description`, `default_branch`, `languages`, `license`, `topics`
and `stars` are fetched from GitHub on each call, so they describe the repository **today**, not
the pinned commit (ADR-020). `commit_sha`, `file_count` and `ingested_at` come from the snapshot.
`license` is an SPDX id, or null if GitHub can't identify it.
```json
{"full_name": "owner/name", "description": "…", "default_branch": "main",
 "commit_sha": "a1b2…", "languages": {"Python": 81234, "TypeScript": 1200},
 "license": "MIT", "topics": ["…"], "stars": 1234, "file_count": 412,
 "ingested_at": "2026-12-11T10:00:00Z"}
```

### `list_repository_tree`
| Input | Type | Default | Limits |
|---|---|---|---|
| `path` | string | `""` (root) | relative POSIX path |
| `depth` | int | 2 | 1–5 |
| `max_entries` | int | 500 | 1–1000 |

```json
{"path": "src", "entries": [{"path": "src/auth.py", "type": "file", "size_bytes": 4096},
                            {"path": "src/api", "type": "dir", "size_bytes": null}],
 "truncated": false}
```
`truncated` means entries were dropped to fit `max_entries` (the shallowest are kept). Stopping
at `depth` is not truncation.

### `read_file`
| Input | Type | Default | Limits |
|---|---|---|---|
| `path` | string | — | must exist in the snapshot |
| `start_line` | int | 1 | ≥ 1 |
| `end_line` | int | `start_line + 399` | at most 400 lines per call |

```json
{"path": "src/auth.py", "commit_sha": "a1b2…", "start_line": 1, "end_line": 120,
 "total_lines": 120, "language": "python",
 "content": "1: import jwt\n2: …", "truncated": false}
```
The returned range is the evidence that citations are checked against, so `end_line` is the last
line actually returned. Content is capped at 60,000 characters and each line at 2,000.
`truncated` means the file continues after `end_line`, or a line was shortened.

### `search_repository`
| Input | Type | Default | Limits |
|---|---|---|---|
| `query` | string | — | 2–200 chars; literal text (not regex) |
| `path_glob` | string | none | up to 200 chars. `*` and `?` stay within a directory, `**` crosses them; without a `/` it matches file names anywhere |
| `max_results` | int | 20 | 1–50 |

Case-insensitive. Files are selected by literal substring (trigram index) or by any of the
query's words (full-text index), and the best 50 are scored line by line:

- A line containing the whole query scores 0.7–1.0 (trigram similarity plus file rank).
- A line containing only some words scores below 0.7, by the share of words it contains.
- A single-word query that matches literally returns only literal matches.
- At most 5 lines per file. Snippets are at most 200 characters.

There is no stemming. The full-text index covers only the first 256K characters of a file
(ADR-018); literal matching covers all of it. Statement timeout: 3 s.
```json
{"matches": [{"path": "src/auth.py", "line": 18, "snippet": "def verify_token(token: str) -> Claims:",
              "score": 0.92}],
 "truncated": false}
```

### `get_commit_history`
| Input | Type | Default | Limits |
|---|---|---|---|
| `path` | string | none (whole repo) | filters to commits touching this path |
| `limit` | int | 20 | 1–50 |

Commits reachable from the snapshot SHA, newest first (GitHub REST).
```json
{"commits": [{"sha": "c3d4…", "author_name": "Jane Doe", "authored_at": "2026-11-02T09:15:00Z",
              "headline": "Fix token expiry check"}],
 "truncated": true}
```
Author emails are never returned, and email addresses inside author names and commit messages
are replaced with `[email removed]`.

### `get_commit_details`
| Input | Type | Notes |
|---|---|---|
| `sha` | string | 7–40 hex chars |

```json
{"sha": "c3d4…", "message": "Fix token expiry check\n\n…", "author_name": "Jane Doe",
 "authored_at": "…",
 "files": [{"path": "src/auth.py", "status": "modified", "additions": 3, "deletions": 1,
            "patch_preview": "@@ -40,7 +40,9 @@ …"}],
 "truncated": false}
```
The commit must be the pinned commit or one of its ancestors, checked with GitHub's compare API;
anything else, including newer commits and commits from forks, is `NOT_FOUND`.

Limits: 50 files, 2,000 patch characters per file and 12,000 in total, 4,000 message characters.
`patch_preview` is null for binary files or once the total is used up.

## The agent's client

`connect(url, token, RepositoryContext(repository, commit_sha))` yields `RepositoryTools`:

- `list_tools()` returns function-calling definitions with `repository` and `commit_sha` removed.
- `call_tool(name, arguments)` always overwrites those two with the context, and returns the
  structured result.
- Every failure raises `ToolCallError(code, message)`: tool errors keep their code, an unknown
  tool is `INVALID_ARGUMENT`, other protocol failures are `UPSTREAM_ERROR`.
- If the server can't be reached it raises the subclass `McpUnavailableError`. After a protocol
  error the client lists the tools again to tell a crashed tool from a broken server.
- Exceptions raised inside `async with connect(...)` come out as themselves, not wrapped in the
  SDK's `ExceptionGroup`.

## Testing

- Contract tests call the server through a real MCP client session over its HTTP app (in
  process), against real Postgres, with GitHub mocked by respx. One test starts the stdio server
  as a subprocess.
- Manual check: MCP Inspector over stdio.
