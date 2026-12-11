import re

_REPOSITORY_URL = re.compile(
    r"https://github\.com/"
    r"(?P<owner>[A-Za-z0-9](?:[A-Za-z0-9-]{0,38}))/"
    r"(?P<name>[A-Za-z0-9._-]{1,100}?)"
    r"(?:\.git)?/?"
)
# git's own ref rules forbid these; "." segments would also be collapsed out of the request path
_FORBIDDEN_IN_REF = re.compile(r"[\x00-\x20\x7f~^:?*\[\\]|\.\.|//|^[/.]|[/.]$|/\.")


def parse_repository_url(url: str) -> tuple[str, str]:
    match = _REPOSITORY_URL.fullmatch(url)
    if match is None or match["name"] in {".", ".."}:
        raise ValueError("Expected a URL of the form https://github.com/{owner}/{name}.")
    return match["owner"], match["name"]


def is_valid_ref(ref: str) -> bool:
    return 0 < len(ref) <= 255 and _FORBIDDEN_IN_REF.search(ref) is None
