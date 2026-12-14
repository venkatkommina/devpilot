"""Who is asking. Depending on AUTH_MODE: nobody in particular, or a signed-in GitHub user."""

import uuid
from typing import Annotated

from fastapi import Depends, Request, Security
from fastapi.security import APIKeyHeader

from devpilot.api.dependencies import SettingsDep
from devpilot.api.security import ACCESS_KEY_HEADER, check_access_key, limit_requests
from devpilot.core.config import Settings
from devpilot.core.errors import AppError
from devpilot.services.auth import CurrentUser, find_user

CSRF_HEADER = "X-DevPilot-CSRF"
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

_access_key = APIKeyHeader(name=ACCESS_KEY_HEADER, auto_error=False)


def session_cookie_name(settings: Settings) -> str:
    return _cookie_name(settings, "devpilot_session")


def oauth_cookie_name(settings: Settings) -> str:
    return _cookie_name(settings, "devpilot_oauth")


def secure_cookies(settings: Settings) -> bool:
    return settings.app_env == "production"


def _cookie_name(settings: Settings, name: str) -> str:
    # __Host- stops other subdomains setting the cookie; browsers only accept it over HTTPS
    return f"__Host-{name}" if secure_cookies(settings) else name


async def authenticate(
    request: Request,
    settings: SettingsDep,
    supplied_key: Annotated[str | None, Security(_access_key)],
) -> CurrentUser | None:
    """Returns the user in github mode, and None in the modes that have no users."""
    mode = settings.resolved_auth_mode
    if mode == "key":
        check_access_key(settings, supplied_key)
    if mode != "github":
        return None
    user = await _signed_in_user(request, settings)
    if user is None:
        raise AppError(401, "not-signed-in", "Unauthorized", "Sign in to continue.")
    check_csrf(request, settings)
    return user


UserDep = Annotated[CurrentUser | None, Depends(authenticate)]


def owner_id(user: UserDep) -> uuid.UUID | None:
    """Whose conversations the request may see. None, without sign-in, means all of them."""
    return None if user is None else user.id


OwnerDep = Annotated[uuid.UUID | None, Depends(owner_id)]


def rate_limit(request: Request, settings: SettingsDep, owner: OwnerDep) -> None:
    limit_requests(request, settings, owner)


def check_csrf(request: Request, settings: Settings) -> None:
    # SameSite doesn't stop sibling subdomains, so writes must also come from a listed origin
    if request.method in SAFE_METHODS:
        return
    if (
        request.headers.get("origin") not in settings.cors_origins
        or request.headers.get(CSRF_HEADER) != "1"
    ):
        raise AppError(403, "csrf-rejected", "Forbidden", "The request did not come from the app.")


async def _signed_in_user(request: Request, settings: Settings) -> CurrentUser | None:
    token = request.cookies.get(session_cookie_name(settings))
    if not token:
        return None
    # its own short session: the services begin their own transactions, and an event stream
    # must not keep a connection
    async with request.app.state.session_factory() as session:
        user = await find_user(session, token)
    # checked every time, so taking someone off the list cuts them off at once
    if user is None or user.github_id not in settings.github_allowlist:
        return None
    return user
