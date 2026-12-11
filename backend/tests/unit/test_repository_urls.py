import pytest

from devpilot.github.urls import is_valid_ref, parse_repository_url


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://github.com/octocat/Hello-World", ("octocat", "Hello-World")),
        ("https://github.com/octocat/Hello-World/", ("octocat", "Hello-World")),
        ("https://github.com/octocat/Hello-World.git", ("octocat", "Hello-World")),
        ("https://github.com/a/my.repo_1", ("a", "my.repo_1")),
        ("https://github.com/owner/.github", ("owner", ".github")),
    ],
)
def test_accepts_repository_urls(url: str, expected: tuple[str, str]) -> None:
    assert parse_repository_url(url) == expected


@pytest.mark.parametrize(
    "url",
    [
        "",
        "github.com/owner/name",
        "http://github.com/owner/name",
        "git@github.com:owner/name.git",
        "ssh://git@github.com/owner/name",
        "file:///etc/passwd",
        "https://gitlab.com/owner/name",
        "https://github.com.evil.test/owner/name",
        "https://evil.test/github.com/owner/name",
        "https://github.com@evil.test/owner/name",
        "https://user:token@github.com/owner/name",
        "https://github.com:8080/owner/name",
        "https://api.github.com/owner/name",
        "https://github.com/owner",
        "https://github.com/owner/",
        "https://github.com/owner/name/tree/main",
        "https://github.com/owner/name?tab=readme",
        "https://github.com/owner/name#readme",
        "https://github.com/owner/..",
        "https://github.com/owner/.",
        "https://github.com/../name",
        "https://github.com/-owner/name",
        "https://github.com/owner/na me",
        "https://github.com/owner/name%2F..",
        "https://github.com/owner/name\n",
        " https://github.com/owner/name",
    ],
)
def test_rejects_everything_else(url: str) -> None:
    with pytest.raises(ValueError, match="Expected a URL"):
        parse_repository_url(url)


@pytest.mark.parametrize("ref", ["main", "feat/thing", "v1.2.3", "a" * 40, "release-2.x"])
def test_accepts_refs(ref: str) -> None:
    assert is_valid_ref(ref)


@pytest.mark.parametrize(
    "ref",
    [
        "",
        ".",
        "..",
        "../../user",
        "main/../..",
        "/main",
        "main/",
        "a//b",
        "a/./b",
        "has space",
        "a?b",
        "a\\b",
        "a\nb",
        "x" * 256,
    ],
)
def test_rejects_refs_that_could_change_the_request_path(ref: str) -> None:
    assert not is_valid_ref(ref)
