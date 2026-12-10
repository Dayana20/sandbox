"""
    GET /health/ready: can this process serve workflow requests?

    `/health` only says the process is up and is what the container restarts
    on. This one also needs the database to answer and to hold a schema this
    release can use, so a missing, unreachable or unmigrated database is not
    reported as healthy. Releases and alerts read it. It is behind the gateway
    login like every route that is not on the public list.
"""

import logging

from fastapi import APIRouter
from starlette.responses import JSONResponse

from app.api.responses import error_responses
from app.db import schema
from app.db.session import get_engine

router = APIRouter(prefix="/health", tags=["health"])
logger = logging.getLogger("app.readiness")


def _not_ready(code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=503, content={"error": {"code": code, "message": message}})


@router.get("/ready", responses=error_responses(503))
def ready() -> JSONResponse:
    try:
        known = schema.known_revisions()
        state = schema.schema_state(schema.database_revision(get_engine()), known)
    except Exception as exc:
        # The type only: a driver's message can contain the database URL.
        logger.error("readiness_failed reason=database_unavailable error=%s", type(exc).__name__)
        return _not_ready("database_unavailable", "The database is not reachable")
    if state not in schema.SERVABLE:
        logger.error("readiness_failed reason=schema_%s", state)
        return _not_ready("schema_not_ready", "The database schema is not ready for this release")
    return JSONResponse({"status": "ok", "schema": state})
