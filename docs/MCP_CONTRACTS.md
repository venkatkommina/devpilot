# MCP tool contracts (Iteration 1)

Status: **planned** — nothing is implemented yet.

## Server

- Name: `devpilot`. Built with the official `mcp` Python SDK, **exact version pinned**.
- Transports: Streamable HTTP at `/mcp` (used by the agent; `Authorization: Bearer <MCP_SERVER_TOKEN>`),
  and stdio (local use from Claude Desktop, Claude Code, MCP Inspector).
- All tools are **read-only** and declare both `inputSchema` and `outputSchema`; results are
  returned as structured content.
- Before implementing, check the installed SDK's API (v1.x vs v2.x differ in client and
  transport APIs). Record the chosen version in [DECISIONS.md](DECISIONS.md).

## Common parameters

Every tool accepts:

| Field | Type | Notes |
|---|---|---|
| `repository` | string `owner/name` | Required |
| `commit_sha` | string (40 hex) | Optional; defaults to the latest `ready` snapshot |

The DevPilot agent's MCP client **injects these two fields** from the run context and removes
them from the tool schemas shown to the LLM. The model cannot choose another repository.
External MCP clients pass them explicitly.

## Errors

Tool failures return `isError: true` with structured content:
```json
{"error": {"code": "NOT_FOUND", "message": "File 'src/x.py' not found at a1b2…"}}
```
Codes: `INVALID_ARGUMENT`, `NOT_FOUND`, `SNAPSHOT_NOT_READY`, `RATE_LIMITED`, `UPSTREAM_ERROR`,
`LIMIT_EXCEEDED`. Protocol-level errors (unknown tool, malformed request) are left to the SDK.

## Tools

### `get_repo_metadata`
Input: common parameters only.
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
The returned range is the evidence that citations are checked against.

### `search_repository`
| Input | Type | Default | Limits |
|---|---|---|---|
| `query` | string | — | 2–200 chars; literal text (not regex) |
| `path_glob` | string | none | e.g. `src/**/*.py` |
| `max_results` | int | 20 | 1–50 |

Implementation: `pg_trgm` substring/similarity for identifiers combined with Postgres full-text
rank for natural language; statement timeout applied.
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
Author emails are never returned.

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
Patch previews are truncated per file and in total.

## Testing expectations

- Contract tests run the server in-process and call it through a real MCP client session
  (in-memory or HTTP transport), asserting schemas, limits and error codes.
- GitHub calls are mocked with respx.
- Manual check: MCP Inspector and Claude Code can list and call every tool over stdio.
