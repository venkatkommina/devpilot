import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from devpilot.api.middleware import (
    REQUEST_ID_HEADER,
    RequestContextMiddleware,
    UnhandledErrorMiddleware,
)
from devpilot.api.routers import conversations, health, repositories
from devpilot.core.config import Settings, load_settings
from devpilot.core.errors import register_exception_handlers
from devpilot.core.logging import configure_logging
from devpilot.db.engine import create_engine
from devpilot.db.session import create_session_factory
from devpilot.github.client import GitHubClient
from devpilot.services.ingestion import IngestionService
from devpilot.services.sweeper import sweep_orphaned_work

API_PREFIX = "/api/v1"

logger = logging.getLogger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings()
    configure_logging(settings.log_level, settings.log_format)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = create_engine(settings)
        session_factory = create_session_factory(engine)
        github = GitHubClient(settings.github_token)
        ingestion = IngestionService(session_factory, github, settings)
        app.state.session_factory = session_factory
        app.state.github = github
        app.state.ingestion = ingestion
        try:
            await sweep_orphaned_work(session_factory)
        except Exception as exc:
            # still start, so /ready can report the problem
            logger.warning("startup sweep failed", extra={"error": type(exc).__name__})
        logger.info("application started", extra={"app_env": settings.app_env})
        try:
            yield
        finally:
            await ingestion.shutdown()
            await github.aclose()
            await engine.dispose()

    app = FastAPI(title="DevPilot API", version="0.1.0", lifespan=lifespan)
    app.state.settings = settings
    register_exception_handlers(app)

    # order matters: the last one added is the outermost
    app.add_middleware(UnhandledErrorMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=[REQUEST_ID_HEADER],
    )
    app.add_middleware(RequestContextMiddleware)

    for router in (health.router, repositories.router, conversations.router):
        app.include_router(router, prefix=API_PREFIX)
    return app
