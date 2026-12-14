import base64
import hashlib
import json
import logging
import secrets
from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import RedirectResponse

from devpilot.api.auth import (
    UserDep,
    check_csrf,
    oauth_cookie_name,
    secure_cookies,
    session_cookie_name,
)
from devpilot.api.dependencies import SessionDep, SettingsDep
from devpilot.api.schemas import UserOut
from devpilot.api.security import auth_rate_limit
from devpilot.core.config import Settings
from devpilot.github.oauth import GitHubOAuth, OAuthError
from devpilot.services import auth

CALLBACK_PATH = "/api/v1/auth/github/callback"
OAUTH_COOKIE_SECONDS = 600
MAX_NEXT_CHARS = 512

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/auth", tags=["auth"])


@router.get("/github/login", status_code=302, dependencies=[Depends(auth_rate_limit)])
async def login(
    request: Request, settings: SettingsDep, next_path: Annotated[str, Query(alias="next")] = "/"
) -> RedirectResponse:
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
    oauth: GitHubOAuth = request.app.state.oauth
    response = RedirectResponse(
        oauth.authorize_url(
            redirect_uri=settings.public_api_url + CALLBACK_PATH,
            state=state,
            code_challenge=challenge.decode().rstrip("="),
        ),
        status_code=302,
    )
    pending = json.dumps([state, verifier, safe_next(next_path)])
    _set_cookie(
        response,
        settings,
        oauth_cookie_name(settings),
        base64.urlsafe_b64encode(pending.encode()).decode(),
        max_age=OAUTH_COOKIE_SECONDS,
    )
    return response


@router.get("/github/callback", status_code=303, dependencies=[Depends(auth_rate_limit)])
async def callback(
    request: Request,
    settings: SettingsDep,
    session: SessionDep,
    state: str = "",
    code: str = "",
) -> RedirectResponse:
    pending = _read_pending(request.cookies.get(oauth_cookie_name(settings)))
    if pending is None or not secrets.compare_digest(pending[0].encode(), state.encode()):
        return _refused(settings, "expired")
    _, verifier, next_path = pending
    if not code:
        return _refused(settings, "github_error")

    oauth: GitHubOAuth = request.app.state.oauth
    try:
        identity = await oauth.identify(
            code=code,
            code_verifier=verifier,
            redirect_uri=settings.public_api_url + CALLBACK_PATH,
        )
    except OAuthError as exc:
        logger.warning("sign-in failed", extra={"error": str(exc)})
        return _refused(settings, "github_error")
    if identity.id not in settings.github_allowlist:
        logger.warning("sign-in refused", extra={"github_id": identity.id})
        return _refused(settings, "not_allowed")

    ttl = timedelta(days=settings.session_ttl_days)
    token = await auth.sign_in(session, identity, ttl)
    response = RedirectResponse(settings.web_app_url + next_path, status_code=303)
    _set_cookie(
        response,
        settings,
        session_cookie_name(settings),
        token,
        max_age=int(ttl.total_seconds()),
    )
    _delete_cookie(response, settings, oauth_cookie_name(settings))
    response.headers["Cache-Control"] = "no-store"
    return response


@router.get("/me")
async def me(user: UserDep, response: Response) -> UserOut:
    response.headers["Cache-Control"] = "no-store"
    return UserOut.model_validate(user)


# not behind `authenticate`: signing out with an expired session should still clear the cookie
@router.post("/logout", status_code=204)
async def logout(request: Request, settings: SettingsDep, session: SessionDep) -> Response:
    check_csrf(request, settings)
    if token := request.cookies.get(session_cookie_name(settings)):
        await auth.sign_out(session, token)
    response = Response(status_code=204)
    _delete_cookie(response, settings, session_cookie_name(settings))
    return response


def safe_next(path: str) -> str:
    """A path on the web app, or "/". Browsers read `\\` as `/` and drop tabs and newlines."""
    if (
        not path.startswith("/")
        or path.startswith("//")
        or "\\" in path
        or not path.isprintable()
        or len(path) > MAX_NEXT_CHARS
    ):
        return "/"
    return path


def _read_pending(value: str | None) -> tuple[str, str, str] | None:
    if not value:
        return None
    try:
        state, verifier, next_path = json.loads(base64.urlsafe_b64decode(value.encode()))
    except (ValueError, TypeError):
        return None
    if not all(isinstance(part, str) for part in (state, verifier, next_path)) or not state:
        return None
    return state, verifier, safe_next(next_path)


def _refused(settings: Settings, reason: str) -> RedirectResponse:
    response = RedirectResponse(f"{settings.web_app_url}/?auth_error={reason}", status_code=303)
    _delete_cookie(response, settings, oauth_cookie_name(settings))
    return response


def _set_cookie(
    response: Response, settings: Settings, name: str, value: str, *, max_age: int
) -> None:
    response.set_cookie(
        name,
        value,
        max_age=max_age,
        path="/",
        secure=secure_cookies(settings),
        httponly=True,
        samesite="lax",
    )


def _delete_cookie(response: Response, settings: Settings, name: str) -> None:
    response.delete_cookie(
        name, path="/", secure=secure_cookies(settings), httponly=True, samesite="lax"
    )
