import re
from collections.abc import Iterable, Sequence

from devpilot.agent.state import Citation, Evidence

_BRACKETED = re.compile(r"\[([^\[\]\n]+)\]")
_REFERENCE = re.compile(r"`?([^\s,;:`][^,;:`]*?)`?:L?(\d{1,8})(?:\s*[-\u2013]\s*L?(\d{1,8}))?`?")


def parse_citations(answer: str) -> list[tuple[str, int, int]]:
    found: dict[tuple[str, int, int], None] = {}
    for bracketed in _BRACKETED.findall(answer):
        for part in re.split(r"[,;]", bracketed):
            match = _REFERENCE.fullmatch(part.strip())
            # a path has a letter in it; without this, a slice like x[0:3] looks like one
            if match and any(character.isalpha() for character in match[1]):
                path, start, end = match.groups()
                found[(path, int(start), int(end or start))] = None
    return list(found)


def verify_citations(answer: str, evidence: Sequence[Evidence], commit_sha: str) -> list[Citation]:
    return [
        Citation(
            path=path,
            start_line=start,
            end_line=end,
            commit_sha=commit_sha,
            verified=was_read(path, start, end, commit_sha, evidence),
        )
        for path, start, end in parse_citations(answer)
    ]


def was_read(
    path: str, start: int, end: int, commit_sha: str, evidence: Iterable[Evidence]
) -> bool:
    if start < 1 or end < start:
        return False
    ranges = sorted(
        (item["start_line"], item["end_line"])
        for item in evidence
        if item["path"] == path and item["commit_sha"] == commit_sha
    )
    # a citation may span several reads, as long as they leave no gap
    needed = start
    for first, last in ranges:
        if first > needed:
            break
        needed = max(needed, last + 1)
    return needed > end
