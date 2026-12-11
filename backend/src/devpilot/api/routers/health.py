import asyncio
import logging
from typing import Literal

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel
from sqlalchemy import text

from devpilot.api.dependencies import SessionDep
from devpilot.core.errors import problem_response

READINESS_TIMEOUT_SECONDS = 3.0

logger = logging.getLogger(__name__)
router = APIRouter(tags=["health"])


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"


class ReadyResponse(BaseModel):
    status: Literal["ready"] = "ready"
    checks: dict[str, str]


@router.get("/health")
async def health() -> HealthResponse:
    return HealthResponse()


@router.get("/ready", response_model=ReadyResponse, responses={503: {}})
async def ready(request: Request, session: SessionDep) -> ReadyResponse | Response:
    try:
        async with asyncio.timeout(READINESS_TIMEOUT_SECONDS):
            await session.execute(text("SELECT 1"))
    except Exception as exc:
        logger.warning("database readiness check failed", extra={"error": type(exc).__name__})
        return problem_response(
            status=503,
            instance=request.url.path,
            type_="/problems/not-ready",
            title="Service not ready",
            detail="A required dependency is unavailable.",
            extensions={"checks": {"database": "unavailable"}},
        )
    return ReadyResponse(checks={"database": "ok"})
