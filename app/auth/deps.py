import re
from dataclasses import dataclass
from typing import Annotated

from fastapi import Header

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
