import re

import pytest

from devpilot.github.client import CommitFile
from devpilot.mcp_server import content
from devpilot.mcp_server.errors import ErrorCode, ToolFailure
from devpilot.mcp_server.search import (
    MAX_SNIPPET_CHARS,
    escape_like,
    glob_to_regex,
    query_terms,
    snippet,
)


def numbered(count: int) -> str:
    return "".join(f"line {n}\n" for n in range(1, count + 1))


@pytest.mark.parametrize(
    ("value", "escaped"),
    [("50%", r"50\%"), ("a_b", r"a\_b"), ("C:\\x", r"C:\\x"), (r"\%", r"\\\%"), ("plain", "plain")],
)
def test_escapes_like_wildcards(value: str, escaped: str) -> None:
    assert escape_like(value) == escaped


@pytest.mark.parametrize(
    ("glob", "path", "matches"),
    [
        ("src/**/*.py", "src/a.py", True),
        ("src/**/*.py", "src/deep/er/a.py", True),
        ("src/**/*.py", "tests/a.py", False),
        ("src/*.py", "src/deep/a.py", False),
        ("*.py", "src/deep/a.py", True),
        ("*.py", "a.pyc", False),
        ("docs/**", "docs/a/b.md", True),
        ("a?.txt", "ab.txt", True),
        ("a?.txt", "a/.txt", False),
        ("a.b", "axb", False),
        ("[id].tsx", "app/[id].tsx", True),
        ("[id].tsx", "app/i.tsx", False),
        ("(a|b)+", "a", False),
    ],
)
def test_globs_treat_everything_but_wildcards_literally(
    glob: str, path: str, matches: bool
) -> None:
    assert bool(re.search(glob_to_regex(glob), path)) is matches


def test_query_terms_drop_short_words_stop_words_and_punctuation() -> None:
    assert query_terms("Where is the verify_token() for a JWT? verify") == [
        "verify",
        "token",
        "jwt",
    ]
    assert query_terms("-> () & | !") == []


def test_long_snippets_are_centred_on_the_match() -> None:
    line = "x" * 500 + " needle " + "y" * 500

    result = snippet(line, "needle")

    assert "needle" in result
    assert len(result) <= MAX_SNIPPET_CHARS + 2
    assert result.startswith("…") and result.endswith("…")


def test_reads_a_whole_short_file() -> None:
    result = content.read_lines("a\r\nb\n", 1, None)

    assert (result.start_line, result.end_line, result.total_lines) == (1, 2, 2)
    assert result.content == "1: a\n2: b"
    assert not result.truncated


def test_reads_at_most_400_lines_by_default() -> None:
    result = content.read_lines(numbered(1000), 101, None)

    assert (result.start_line, result.end_line, result.total_lines) == (101, 500, 1000)
    assert result.truncated


def test_a_range_ending_at_the_last_line_is_not_truncated() -> None:
    result = content.read_lines(numbered(10), 8, 50)

    assert result.end_line == 10
    assert not result.truncated


def test_only_newlines_separate_lines() -> None:
    assert content.read_lines("a\x0cb\u2028c\n", 1, None).total_lines == 1


def test_shortens_very_long_lines() -> None:
    result = content.read_lines("x" * 10_000, 1, None)

    assert len(result.content) < content.MAX_LINE_CHARS + 10
    assert result.truncated


def test_reports_only_the_lines_that_fit_in_the_size_limit() -> None:
    result = content.read_lines(("y" * 1000 + "\n") * 200, 1, None)

    assert len(result.content) <= content.MAX_CONTENT_CHARS
    assert result.end_line == result.content.count("\n") + 1
    assert result.end_line < 200
    assert result.truncated


def test_an_empty_file_has_no_lines() -> None:
    result = content.read_lines("", 1, None)

    assert (result.end_line, result.total_lines, result.content) == (0, 0, "")


@pytest.mark.parametrize(
    ("start", "end", "code"),
    [
        (1, 401, ErrorCode.LIMIT_EXCEEDED),
        (5, 4, ErrorCode.INVALID_ARGUMENT),
        (11, None, ErrorCode.INVALID_ARGUMENT),
    ],
)
def test_rejects_bad_ranges(start: int, end: int | None, code: ErrorCode) -> None:
    with pytest.raises(ToolFailure) as excinfo:
        content.read_lines(numbered(10), start, end)

    assert excinfo.value.code == code


@pytest.mark.parametrize(
    ("path", "expected"), [("", ""), (".", ""), ("./src/", "src"), ("a/b.py", "a/b.py")]
)
def test_normalizes_paths(path: str, expected: str) -> None:
    assert content.normalize_path(path) == expected


@pytest.mark.parametrize("path", ["/etc/passwd", "../secret", "a/../../b"])
def test_rejects_paths_outside_the_repository(path: str) -> None:
    with pytest.raises(ToolFailure):
        content.normalize_path(path)


FILES = [("README.md", 1), ("src/a.py", 2), ("src/pkg/b.py", 3), ("src/pkg/sub/c.py", 4)]


def test_builds_a_tree_to_the_requested_depth() -> None:
    entries, truncated = content.build_tree(FILES, "", 2, 100)

    assert [(e.path, e.type) for e in entries] == [
        ("README.md", "file"),
        ("src", "dir"),
        ("src/a.py", "file"),
        ("src/pkg", "dir"),
    ]
    assert not truncated


def test_a_truncated_tree_keeps_the_shallow_entries() -> None:
    entries, truncated = content.build_tree(FILES, "", 5, 2)

    assert [e.path for e in entries] == ["README.md", "src"]
    assert truncated


def test_removes_email_addresses() -> None:
    message = "Fix\n\nCo-authored-by: Jane <jane.doe+x@users.noreply.github.com>"

    assert "@" not in content.redact_emails(message)
    assert content.redact_emails("use @dataclass") == "use @dataclass"


def _change(name: str, patch: str | None) -> CommitFile:
    return CommitFile(filename=name, status="modified", additions=1, deletions=0, patch=patch)


def test_limits_patches_per_file_and_in_total() -> None:
    changes, truncated = content.preview_changes(
        [_change(f"{n}.py", "+" * 5000) for n in range(10)]
    )

    sizes = [len(c.patch_preview or "") for c in changes]
    assert max(sizes) <= content.MAX_PATCH_CHARS + 1
    assert sum(sizes) <= content.MAX_TOTAL_PATCH_CHARS + len(changes)
    assert changes[-1].patch_preview is None
    assert truncated


def test_limits_the_number_of_changed_files() -> None:
    changes, truncated = content.preview_changes([_change(f"{n}", None) for n in range(80)])

    assert len(changes) == content.MAX_CHANGED_FILES
    assert truncated


def test_small_changes_are_not_truncated() -> None:
    changes, truncated = content.preview_changes([_change("a.py", "+x"), _change("bin", None)])

    assert [c.patch_preview for c in changes] == ["+x", None]
    assert not truncated
