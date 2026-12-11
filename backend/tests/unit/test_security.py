import pytest
from fastapi import Request

from devpilot.api.security import RateLimiter, client_ip


class Clock:
    now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_limits_each_client_over_a_sliding_minute() -> None:
    clock = Clock()
    limiter = RateLimiter(2, clock)

    assert limiter.hit("a") is None
    clock.now += 30
    assert limiter.hit("a") is None
    assert limiter.hit("a") == 30
    assert limiter.hit("b") is None

    clock.now += 30
    assert limiter.hit("a") is None
    assert limiter.hit("a") == 30


def test_rejected_requests_do_not_extend_the_wait() -> None:
    clock = Clock()
    limiter = RateLimiter(1, clock)
    limiter.hit("a")

    for _ in range(5):
        clock.now += 10
        limiter.hit("a")
    clock.now += 10

    assert limiter.hit("a") is None


def request(*forwarded: str, peer: str = "10.0.0.1") -> Request:
    headers = [(b"x-forwarded-for", value.encode()) for value in forwarded]
    return Request({"type": "http", "headers": headers, "client": (peer, 1234)})


@pytest.mark.parametrize(
    ("forwarded", "trusted", "expected"),
    [
        ((), 0, "10.0.0.1"),
        (("1.1.1.1",), 0, "10.0.0.1"),
        (("1.1.1.1",), 1, "1.1.1.1"),
        (("6.6.6.6, 1.1.1.1",), 1, "1.1.1.1"),
        (("6.6.6.6, 1.1.1.1, 2.2.2.2",), 2, "1.1.1.1"),
        (("6.6.6.6", "1.1.1.1"), 1, "1.1.1.1"),
        ((), 1, "10.0.0.1"),
        (("1.1.1.1",), 2, "10.0.0.1"),
    ],
)
def test_forwarded_addresses_count_only_behind_trusted_proxies(
    forwarded: tuple[str, ...], trusted: int, expected: str
) -> None:
    assert client_ip(request(*forwarded), trusted) == expected
