import asyncio
import hmac
import logging
from typing import Any

from mcp.server import Server
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.applications import Starlette
from starlette.datastructures import Headers
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.types import ASGIApp, Receive, Scope, Send

from devpilot.api.middleware import RequestContextMiddleware

HEALTH_PATH = "/health"

logger = logging.getLogger(__name__)


# The SDK's built-in auth expects an OAuth issuer; this service only needs a shared secret.
class BearerTokenMiddleware:
    def __init__(self, app: ASGIApp, token: SecretStr) -> None:
        self.app = app
        self._expected = f"Bearer {token.get_secret_value()}".encode()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan" or scope.get("path") == HEALTH_PATH:
            await self.app(scope, receive, send)
            return
        supplied = Headers(scope=scope).get("authorization", "").encode()
        if not hmac.compare_digest(supplied, self._expected):
            response = JSONResponse(
                {"error": "unauthorized"}, status_code=401, headers={"WWW-Authenticate": "Bearer"}
            )
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)


def create_http_app(
    server: Server[Any],
    token: SecretStr,
    sessions: async_sessionmaker[AsyncSession],
    *,
    host: str,
    log_requests: bool = True,
) -> Starlette:
    async def health(request: Request) -> JSONResponse:
        try:
            async with asyncio.timeout(3), sessions() as session:
                await session.execute(text("SELECT 1"))
        except Exception as exc:
            logger.warning("database health check failed", extra={"error": type(exc).__name__})
            return JSONResponse({"status": "unavailable"}, status_code=503)
        return JSONResponse({"status": "ok"})

    app = server.streamable_http_app(
        # tools are plain request/response, so there is no session state to keep
        stateless_http=True,
        json_response=True,
        # on a loopback host the SDK also checks Host and Origin headers
        host=host,
        custom_starlette_routes=[Route(HEALTH_PATH, health)],
    )
    # the last one added is the outermost
    app.add_middleware(BearerTokenMiddleware, token=token)
    if log_requests:
        app.add_middleware(RequestContextMiddleware)
    return app
