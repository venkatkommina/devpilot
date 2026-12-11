import re
import uuid

from sqlalchemy import Boolean, Float, Integer, Text, Uuid, bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from devpilot.mcp_server.errors import ErrorCode, ToolFailure
from devpilot.mcp_server.schemas import SearchMatch, SearchResults

STATEMENT_TIMEOUT_MS = 3000
MAX_MATCHES_PER_FILE = 5
# independent of max_results, so asking for fewer results doesn't change which one ranks first
MAX_FILES_SCORED = 50
MAX_SNIPPET_CHARS = 200
MAX_TERMS = 10
_QUERY_CANCELED = "57014"

_STOP_WORDS = frozenset(
    "and are can does for from how into the that this what when where which who why with".split()  # noqa: SIM905
)

# Files are picked using the indexes: trigram for the literal string, full-text for the words.
# Their lines are then scored. A literal hit (0.7 to 1.0) always beats a words-only hit (under 0.7).
_SEARCH = text(
    """
    WITH files AS (
        SELECT path, content,
               ts_rank(search, to_tsquery('simple', :tsquery), 32) AS rank,
               count(*) OVER () AS file_total
        FROM snapshot_files
        WHERE snapshot_id = :snapshot_id
          AND (:path_regex IS NULL OR path ~ :path_regex)
          AND (content ILIKE :pattern OR search @@ to_tsquery('simple', :tsquery))
        ORDER BY content ILIKE :pattern DESC, rank DESC, path
        LIMIT :max_files
    ),
    lines AS (
        SELECT f.path, f.rank, f.file_total, l.line, l.number,
               l.line ILIKE :pattern AS literal,
               (SELECT count(*) FROM unnest(:term_patterns) AS term
                WHERE l.line ILIKE term) AS term_hits
        FROM files f
        CROSS JOIN LATERAL string_to_table(f.content, E'\\n') WITH ORDINALITY AS l(line, number)
    ),
    scored AS (
        SELECT path, number, line, file_total, literal,
               bool_or(literal) OVER () AS any_literal,
               CASE WHEN literal THEN 0.7 + 0.2 * similarity(line, :query) + 0.1 * rank
                    ELSE 0.6 * term_hits / :term_count + 0.09 * rank
               END AS score
        FROM lines
        WHERE literal OR term_hits > 0
    ),
    ranked AS (
        SELECT *,
               row_number() OVER (PARTITION BY path ORDER BY score DESC, number) AS position,
               count(*) OVER () AS line_total
        FROM scored
        -- an identifier found verbatim shouldn't drag in every line sharing part of its name
        WHERE literal OR NOT (:single_word AND any_literal)
    )
    SELECT path, number, line, score, line_total, file_total
    FROM ranked
    WHERE position <= :per_file
    ORDER BY score DESC, path, number
    LIMIT :max_results
    """
).bindparams(
    bindparam("snapshot_id", type_=Uuid),
    bindparam("query", type_=Text),
    bindparam("pattern", type_=Text),
    bindparam("tsquery", type_=Text),
    bindparam("path_regex", type_=Text),
    bindparam("term_patterns", type_=ARRAY(Text)),
    bindparam("term_count", type_=Float),
    bindparam("single_word", type_=Boolean),
    bindparam("max_files", type_=Integer),
    bindparam("max_results", type_=Integer),
    bindparam("per_file", type_=Integer),
)


def escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def glob_to_regex(glob: str) -> str:
    parts: list[str] = []
    for piece in re.split(r"(\*\*/|\*\*|\*|\?)", glob):
        if piece == "**/":
            parts.append("(?:.*/)?")
        elif piece == "**":
            parts.append(".*")
        elif piece == "*":
            parts.append("[^/]*")
        elif piece == "?":
            parts.append("[^/]")
        else:
            parts.append(re.escape(piece))
    anchor = "^" if "/" in glob else "(?:^|/)"
    return anchor + "".join(parts) + "$"


def query_terms(query: str) -> list[str]:
    # letters and digits only, so a term is always safe inside to_tsquery
    words = re.findall(r"[^\W_]+", query.lower())
    useful = [word for word in words if len(word) >= 3 and word not in _STOP_WORDS]
    return list(dict.fromkeys(useful))[:MAX_TERMS]


def snippet(line: str, query: str) -> str:
    line = line.strip()
    if len(line) <= MAX_SNIPPET_CHARS:
        return line
    lowered = line.lower()
    found = (lowered.find(needle) for needle in [query.lower(), *query_terms(query)])
    position = next((index for index in found if index >= 0), 0)
    start = max(0, min(position - MAX_SNIPPET_CHARS // 4, len(line) - MAX_SNIPPET_CHARS))
    end = start + MAX_SNIPPET_CHARS
    return ("…" if start else "") + line[start:end] + ("…" if end < len(line) else "")


async def search_snapshot(
    sessions: async_sessionmaker[AsyncSession],
    snapshot_id: uuid.UUID,
    query: str,
    path_glob: str | None,
    max_results: int,
) -> SearchResults:
    terms = query_terms(query)
    parameters = {
        "snapshot_id": snapshot_id,
        "query": query,
        "pattern": f"%{escape_like(query)}%",
        "tsquery": " | ".join(terms),
        "path_regex": glob_to_regex(path_glob) if path_glob else None,
        "term_patterns": [f"%{escape_like(term)}%" for term in terms],
        "term_count": max(len(terms), 1),
        "single_word": len(query.split()) == 1,
        "max_files": MAX_FILES_SCORED,
        "max_results": max_results,
        "per_file": MAX_MATCHES_PER_FILE,
    }
    try:
        async with sessions.begin() as session:
            await session.execute(
                text("SELECT set_config('statement_timeout', :timeout, true)"),
                {"timeout": str(STATEMENT_TIMEOUT_MS)},
            )
            rows = (await session.execute(_SEARCH, parameters)).all()
    except DBAPIError as exc:
        if getattr(exc.orig, "sqlstate", None) != _QUERY_CANCELED:
            raise
        raise ToolFailure(
            ErrorCode.LIMIT_EXCEEDED,
            "The search took too long. Use a more specific query or a path_glob.",
        ) from None

    matches = [
        SearchMatch(
            path=row.path,
            line=row.number,
            snippet=snippet(row.line, query),
            score=round(float(row.score), 2),
        )
        for row in rows
    ]
    truncated = bool(rows) and (
        rows[0].line_total > len(rows) or rows[0].file_total > MAX_FILES_SCORED
    )
    return SearchResults(matches=matches, truncated=truncated)
