from fastapi import APIRouter, Request
from starlette.responses import RedirectResponse, Response

from app.core.config import settings


router = APIRouter(
    tags=["health"],
)


@router.get("/", response_model=None)
def read_root(request: Request) -> dict[str, str] | Response:
    """
    Say that the service is running and where to look next.

    A browser (one that asks for HTML) is sent to the Connect page when the
    product serves it, which starts Slack sign-in for a signed-out user. API
    clients and uptime checks still get the JSON below.

    This only answers for the service itself. It never calls Dropbox, Google
    Calendar or Trello and says nothing about whether any of them is set up or
    reachable: `/health/provider` is the check that asks the storage provider.
    """
    wants_html = "text/html" in request.headers.get("accept", "")
    if wants_html and getattr(request.app.state, "connections_page", False):
        return RedirectResponse("/v1/connections", status_code=303)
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
