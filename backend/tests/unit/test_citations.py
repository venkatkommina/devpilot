import pytest

from devpilot.agent.citations import parse_citations, verify_citations, was_read
from devpilot.agent.state import Evidence

SHA = "a" * 40


def read(start: int, end: int, path: str = "src/auth.py", sha: str = SHA) -> Evidence:
    return Evidence(path=path, commit_sha=sha, start_line=start, end_line=end)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Tokens are checked [src/auth.py:10-24].", [("src/auth.py", 10, 24)]),
        ("One line [src/auth.py:7]", [("src/auth.py", 7, 7)]),
        ("In backticks [`src/auth.py:1-2`]", [("src/auth.py", 1, 2)]),
        ("Linked [`src/auth.py`:1-2]", [("src/auth.py", 1, 2)]),
        ("GitHub style [src/auth.py:L3-L9]", [("src/auth.py", 3, 9)]),
        ("Two [a.py:1-2, b.py:3-4]", [("a.py", 1, 2), ("b.py", 3, 4)]),
        ("Two [a.py:1-2; b.py:3]", [("a.py", 1, 2), ("b.py", 3, 3)]),
        ("A name with spaces [docs/my file.md:2]", [("docs/my file.md", 2, 2)]),
        ("Repeated [a.py:1] and [a.py:1]", [("a.py", 1, 1)]),
    ],
)
def test_parses_citations(text: str, expected: list[tuple[str, int, int]]) -> None:
    assert parse_citations(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "no citations",
        "a footnote [1] and a [link](http://x)",
        "x[0:3] slices",
        "src/auth.py:10-24 without brackets",
        "[see: the docs]",
    ],
)
def test_ignores_other_brackets(text: str) -> None:
    assert parse_citations(text) == []


@pytest.mark.parametrize(
    ("start", "end", "evidence", "expected"),
    [
        (10, 20, [read(1, 30)], True),
        (10, 20, [read(10, 20)], True),
        (10, 21, [read(10, 20)], False),
        (9, 20, [read(10, 20)], False),
        (1, 20, [read(1, 10), read(11, 20)], True),
        (1, 20, [read(8, 20), read(1, 12)], True),
        (1, 20, [read(1, 9), read(11, 20)], False),
        (5, 5, [], False),
        (0, 5, [read(1, 10)], False),
        (8, 3, [read(1, 10)], False),
        (1, 5, [read(1, 10, path="src/other.py")], False),
        (1, 5, [read(1, 10, sha="b" * 40)], False),
    ],
)
def test_only_lines_that_were_read_count(
    start: int, end: int, evidence: list[Evidence], expected: bool
) -> None:
    assert was_read("src/auth.py", start, end, SHA, evidence) is expected


def test_each_citation_is_marked() -> None:
    citations = verify_citations(
        "Real [src/auth.py:1-3], invented [src/secret.py:1-3].", [read(1, 5)], SHA
    )

    assert [(c["path"], c["verified"]) for c in citations] == [
        ("src/auth.py", True),
        ("src/secret.py", False),
    ]
    assert all(c["commit_sha"] == SHA for c in citations)
