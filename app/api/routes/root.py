from fastapi import APIRouter
from starlette.responses import Response

from app.core.config import settings


router = APIRouter(
    tags=["health"],
)


@router.get("/")
def read_root() -> dict[str, str]:
    """
    Say that the service is running and where to look next.

    This only answers for the service itself. It never calls Dropbox, Google
    Calendar or Trello and says nothing about whether any of them is set up or
    reachable: `/health/provider` is the check that asks the storage provider.
    """
    return {
        "service": settings.app_name,
        "status": "ok",
        "docs": "/docs",
        "health": "/health",
    }


@router.head("/")
def read_root_head() -> Response:
    """HEAD for uptime checks. No body and no provider call."""
    return Response(status_code=200)
