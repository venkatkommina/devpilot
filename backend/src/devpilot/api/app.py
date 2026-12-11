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
from devpilot.api.routers import health
from devpilot.core.config import Settings, load_settings
from devpilot.core.errors import register_exception_handlers
from devpilot.core.logging import configure_logging
from devpilot.db.engine import create_engine
from devpilot.db.session import create_session_factory

API_PREFIX = "/api/v1"

logger = logging.getLogger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings()
    configure_logging(settings.log_level, settings.log_format)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = create_engine(settings)
        app.state.session_factory = create_session_factory(engine)
        logger.info("application started", extra={"app_env": settings.app_env})
        try:
            yield
        finally:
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

    app.include_router(health.router, prefix=API_PREFIX)
    return app
