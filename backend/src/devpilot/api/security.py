import math
import secrets
import time
import uuid
from collections import deque
from collections.abc import Callable

from fastapi import Request

from devpilot.api.dependencies import SettingsDep
from devpilot.core.config import Settings
from devpilot.core.errors import AppError

ACCESS_KEY_HEADER = "X-DevPilot-Access-Key"
WINDOW_SECONDS = 60.0
MAX_TRACKED_CLIENTS = 10_000


def check_access_key(settings: Settings, supplied: str | None) -> None:
    expected = settings.devpilot_access_key
    if expected is None:
        return
    if supplied is None or not secrets.compare_digest(
        supplied.encode(), expected.get_secret_value().encode()
    ):
        raise AppError(401, "invalid-access-key", "Unauthorized", "Missing or invalid access key.")


class RateLimiter:
    def __init__(self, limit: int, clock: Callable[[], float] = time.monotonic) -> None:
        self._limit = limit
        self._clock = clock
        self._requests: dict[str, deque[float]] = {}

    # returns how many seconds to wait, or None if the request is allowed
    def hit(self, client: str) -> int | None:
        now = self._clock()
        if len(self._requests) >= MAX_TRACKED_CLIENTS:
            self._forget_idle(now)
        recent = self._requests.setdefault(client, deque())
        while recent and recent[0] <= now - WINDOW_SECONDS:
            recent.popleft()
        if len(recent) >= self._limit:
            return math.ceil(recent[0] + WINDOW_SECONDS - now)
        recent.append(now)
        return None

    def _forget_idle(self, now: float) -> None:
        for client, recent in list(self._requests.items()):
            if not recent or recent[-1] <= now - WINDOW_SECONDS:
                del self._requests[client]


# Each proxy appends the address it received the request from to X-Forwarded-For, so only the
# last `trusted_proxies` entries can be believed. Anything before them is whatever the client sent.
def client_ip(request: Request, trusted_proxies: int) -> str:
    if trusted_proxies:
        forwarded = [
            address.strip()
            for header in request.headers.getlist("x-forwarded-for")
            for address in header.split(",")
        ]
        if len(forwarded) >= trusted_proxies:
            return forwarded[-trusted_proxies]
    return request.client.host if request.client else "unknown"


def limit_requests(request: Request, settings: Settings, user_id: uuid.UUID | None) -> None:
    # a signed-in user has their own allowance wherever they are; otherwise it's per address
    client = (
        client_ip(request, settings.trusted_proxy_count) if user_id is None else f"user:{user_id}"
    )
    _hit(request.app.state.rate_limiter, client)


def auth_rate_limit(request: Request, settings: SettingsDep) -> None:
    # its own allowance, so signing in doesn't eat into asking questions
    _hit(request.app.state.auth_limiter, client_ip(request, settings.trusted_proxy_count))


def _hit(limiter: RateLimiter, client: str) -> None:
    wait = limiter.hit(client)
    if wait is not None:
        raise AppError(
            429,
            "rate-limited",
            "Too many requests",
            "Too many requests.",
            headers={"Retry-After": str(wait)},
        )
