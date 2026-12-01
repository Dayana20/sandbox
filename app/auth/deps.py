import re
from dataclasses import dataclass
from typing import Annotated

from fastapi import Header, Request

from app.auth.errors import Unauthenticated
from app.core.config import settings


@dataclass(frozen=True)
class CurrentUser:
    id: str


def get_current_user(
    authorization: Annotated[str | None, Header()] = None,
) -> CurrentUser:
    if settings.auth_mode == "dev" and authorization is not None:
        match = re.fullmatch(r"Bearer dev:([a-z][a-z0-9_-]{0,31})", authorization)
        if match:
            return CurrentUser(id=match.group(1))
    raise Unauthenticated()


def get_api_user(
    request: Request,
    authorization: Annotated[str | None, Header()] = None,
) -> CurrentUser:
    if settings.auth_mode == "dev" and authorization is not None:
        return get_current_user(authorization)

    if getattr(request.app.state, "local_slack_store", None) is None:
        raise Unauthenticated()

    from app.auth.provider_oauth import require_csrf
    from app.auth.slack import current_session

    session = current_session(request)
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        require_csrf(request, session.csrf_token)
    return CurrentUser(id=session.user_id)
