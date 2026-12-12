import logging
from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager, AsyncExitStack, asynccontextmanager

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.types import Receive, Scope, Send

from devpilot.agent.context import ToolClient
from devpilot.agent.llm import create_chat_model
from devpilot.agent.mcp_client import McpUnavailableError, RepositoryContext, connect
from devpilot.api.auth import CSRF_HEADER, authenticate
from devpilot.api.middleware import (
    REQUEST_ID_HEADER,
    RequestContextMiddleware,
    UnhandledErrorMiddleware,
)
from devpilot.api.routers import auth, conversations, health, repositories, runs
from devpilot.api.security import ACCESS_KEY_HEADER, RateLimiter
from devpilot.core.config import Settings, load_settings
from devpilot.core.errors import register_exception_handlers
from devpilot.core.logging import configure_logging
from devpilot.db.engine import create_engine
from devpilot.db.session import create_session_factory
from devpilot.github.client import GitHubClient
from devpilot.github.oauth import GitHubOAuth
from devpilot.mcp_server.http import create_http_app
from devpilot.mcp_server.server import create_server
from devpilot.mcp_server.tools import Services
from devpilot.services.ingestion import IngestionService
from devpilot.services.run_log import RunNotifier
from devpilot.services.run_manager import ModelFactory, RunManager, ToolConnector
from devpilot.services.sweeper import sweep_orphaned_work

API_PREFIX = "/api/v1"
# named rather than "*", which browsers take literally on requests that carry cookies
ALLOWED_HEADERS = [
    "Content-Type",
    "Idempotency-Key",
    "Last-Event-ID",
    REQUEST_ID_HEADER,
    CSRF_HEADER,
    ACCESS_KEY_HEADER,
]

logger = logging.getLogger(__name__)


def create_app(
    settings: Settings | None = None,
    *,
    create_model: ModelFactory | None = None,
    connect_tools: ToolConnector | None = None,
) -> FastAPI:
    settings = settings or load_settings()
    configure_logging(settings.log_level, settings.log_format)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = create_engine(settings)
        session_factory = create_session_factory(engine)
        github = GitHubClient(settings.github_token)
        ingestion = IngestionService(session_factory, github, settings)
        notifier = RunNotifier()
        run_manager = RunManager(
            session_factory,
            notifier,
            settings,
            create_model or (lambda: create_chat_model(settings)),
            connect_tools or _mcp_connector(settings),
        )
        app.state.session_factory = session_factory
        app.state.github = github
        app.state.ingestion = ingestion
        app.state.notifier = notifier
        app.state.runs = run_manager
        oauth = None
        if settings.resolved_auth_mode == "github" and settings.github_oauth_client_secret:
            oauth = GitHubOAuth(
                settings.github_oauth_client_id, settings.github_oauth_client_secret
            )
            app.state.oauth = oauth
        try:
            await sweep_orphaned_work(session_factory)
        except Exception as exc:
            # still start, so /ready can report the problem
            logger.warning("startup sweep failed", extra={"error": type(exc).__name__})
        try:
            async with AsyncExitStack() as stack:
                if settings.mcp_embedded and settings.mcp_server_token is not None:
                    mcp_app = create_http_app(
                        create_server(Services(session_factory, github)),
                        settings.mcp_server_token,
                        session_factory,
                        # a non-loopback host turns off the SDK's Host allow list, which would
                        # reject the public hostname; the bearer token protects the endpoint
                        host="0.0.0.0",  # noqa: S104
                        log_requests=False,
                    )
                    await stack.enter_async_context(mcp_app.router.lifespan_context(mcp_app))
                    app.state.mcp_app = mcp_app
                logger.info("application started", extra={"app_env": settings.app_env})
                yield
        finally:
            await run_manager.shutdown()
            await ingestion.shutdown()
            await github.aclose()
            if oauth:
                await oauth.aclose()
            await engine.dispose()

    app = FastAPI(title="DevPilot API", version="0.1.0", lifespan=lifespan)
    app.state.settings = settings
    app.state.rate_limiter = RateLimiter(settings.rate_limit_per_minute)
    app.state.auth_limiter = RateLimiter(settings.rate_limit_per_minute)
    register_exception_handlers(app)

    # order matters: the last one added is the outermost
    app.add_middleware(UnhandledErrorMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST"],
        allow_headers=ALLOWED_HEADERS,
        expose_headers=[REQUEST_ID_HEADER, "Retry-After"],
    )
    app.add_middleware(RequestContextMiddleware)

    app.include_router(health.router, prefix=API_PREFIX)
    for router in (repositories.router, conversations.router, runs.router):
        app.include_router(router, prefix=API_PREFIX, dependencies=[Depends(authenticate)])
    if settings.resolved_auth_mode == "github":
        app.include_router(auth.router, prefix=API_PREFIX)
    if settings.mcp_embedded:
        # last, so that only paths no API route claims reach it (/mcp, bearer token required)
        app.mount("/", _EmbeddedMcp(app))
    return app


class _EmbeddedMcp:
    """Forwards to the MCP app that the lifespan builds, once the database is connected."""

    def __init__(self, api: FastAPI) -> None:
        self._api = api

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        await self._api.state.mcp_app(scope, receive, send)


def _mcp_connector(settings: Settings) -> ToolConnector:
    def connect_tools(context: RepositoryContext) -> AbstractAsyncContextManager[ToolClient]:
        if settings.mcp_server_token is None:
            raise McpUnavailableError("MCP_SERVER_TOKEN is not set.")
        return connect(settings.mcp_server_url, settings.mcp_server_token, context)

    return connect_tools
