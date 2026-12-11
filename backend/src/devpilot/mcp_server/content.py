import re
from collections.abc import Iterable
from dataclasses import dataclass

from devpilot.github.client import CommitFile
from devpilot.mcp_server.errors import ErrorCode, ToolFailure
from devpilot.mcp_server.schemas import MAX_READ_LINES, ChangedFile, TreeEntry

MAX_LINE_CHARS = 2000
MAX_CONTENT_CHARS = 60_000
MAX_CHANGED_FILES = 50
MAX_PATCH_CHARS = 2000
MAX_TOTAL_PATCH_CHARS = 12_000

_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")


@dataclass(frozen=True)
class LineRange:
    start_line: int
    end_line: int
    total_lines: int
    content: str
    truncated: bool


def normalize_path(path: str) -> str:
    cleaned = path.removeprefix("./").rstrip("/")
    if cleaned == ".":
        return ""
    if cleaned.startswith("/") or ".." in cleaned.split("/"):
        raise ToolFailure(
            ErrorCode.INVALID_ARGUMENT, "Paths must be relative to the repository root."
        )
    return cleaned


def read_lines(content: str, start_line: int, end_line: int | None) -> LineRange:
    # split on "\n" only, to agree with the stored line_count and with search
    lines = content.split("\n")
    if lines[-1] == "":
        lines.pop()
    total = len(lines)

    if end_line is None:
        end_line = start_line + MAX_READ_LINES - 1
    if end_line < start_line:
        raise ToolFailure(ErrorCode.INVALID_ARGUMENT, "end_line is before start_line.")
    if end_line - start_line + 1 > MAX_READ_LINES:
        raise ToolFailure(
            ErrorCode.LIMIT_EXCEEDED, f"At most {MAX_READ_LINES} lines can be read per call."
        )
    if start_line > max(total, 1):
        raise ToolFailure(
            ErrorCode.INVALID_ARGUMENT,
            f"start_line is past the end of the file, which has {total} lines.",
        )

    numbered: list[str] = []
    size = 0
    shortened = False
    for number, line in enumerate(lines[start_line - 1 : end_line], start=start_line):
        line = line.removesuffix("\r")
        if len(line) > MAX_LINE_CHARS:
            line = line[:MAX_LINE_CHARS] + "…"
            shortened = True
        entry = f"{number}: {line}"
        # the range reported must be exactly what was returned, citations are checked against it
        if numbered and size + len(entry) > MAX_CONTENT_CHARS:
            break
        numbered.append(entry)
        size += len(entry) + 1

    last = start_line + len(numbered) - 1
    return LineRange(
        start_line=start_line,
        end_line=last,
        total_lines=total,
        content="\n".join(numbered),
        truncated=shortened or last < total,
    )


def build_tree(
    files: Iterable[tuple[str, int]], root: str, depth: int, max_entries: int
) -> tuple[list[TreeEntry], bool]:
    prefix = f"{root}/" if root else ""
    entries: dict[str, TreeEntry] = {}
    for path, size in files:
        parts = path.removeprefix(prefix).split("/")
        for level in range(1, min(len(parts), depth) + 1):
            entry_path = prefix + "/".join(parts[:level])
            is_file = level == len(parts)
            entries[entry_path] = TreeEntry(
                path=entry_path,
                type="file" if is_file else "dir",
                size_bytes=size if is_file else None,
            )
    # when cutting, keep the shallow entries so the overall layout survives
    shallow_first = sorted(entries.values(), key=lambda e: (e.path.count("/"), e.path))
    kept = sorted(shallow_first[:max_entries], key=lambda e: e.path.split("/"))
    return kept, len(entries) > max_entries


def redact_emails(text: str) -> str:
    return _EMAIL.sub("[email removed]", text)


def clip(text: str, limit: int) -> tuple[str, bool]:
    if len(text) <= limit:
        return text, False
    return text[:limit] + "…", True


def preview_changes(files: list[CommitFile]) -> tuple[list[ChangedFile], bool]:
    truncated = len(files) > MAX_CHANGED_FILES
    remaining = MAX_TOTAL_PATCH_CHARS
    changes: list[ChangedFile] = []
    for file in files[:MAX_CHANGED_FILES]:
        preview = None
        if file.patch is not None:
            allowed = min(MAX_PATCH_CHARS, remaining)
            if allowed:
                preview, cut = clip(file.patch, allowed)
                truncated = truncated or cut
                remaining -= min(len(file.patch), allowed)
            else:
                truncated = True
        changes.append(
            ChangedFile(
                path=file.filename,
                status=file.status,
                additions=file.additions,
                deletions=file.deletions,
                patch_preview=preview,
            )
        )
    return changes, truncated
