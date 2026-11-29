from fastapi import APIRouter
from starlette.responses import Response


router = APIRouter(
    prefix="/health",
    tags=["health"],
)


@router.get("")
def health_check() -> dict[str, str]:
    return {
        "status": "ok"
    }


@router.head("")
def health_check_head() -> Response:
    """HEAD for uptime checks. Same answer as GET, with no body and no provider call."""
    return Response(status_code=200)
