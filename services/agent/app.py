"""
    The agent service (contract C2): a separate process from the execution
    API. Run it with

        uvicorn services.agent.app:create_app --factory --port 8001

    It holds no provider credentials and never calls a provider. It calls the
    execution API with the caller's own Authorization header.
"""

import logging
from collections.abc import Callable
from datetime import timedelta
from typing import Any

import requests
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.responses import Response
from pydantic import BaseModel, ConfigDict, Field

from app.observability import catalog, controls, events
from app.observability.http import metrics_text
from app.observability.metrics import CONTENT_TYPE
from services.agent.admission import Admission, Overloaded
from services.agent.api_client import ApiError, ExecutionApi, HttpExecutionApi
from services.agent.auth import (
    Credential,
    CsrfFailed,
    check_csrf,
    credential_from,
    current_origin,
    origin_from,
)
from services.agent.config import AgentSettings, load_settings
from services.agent.loop import RunLimits
from services.agent.model import Model, build_model
from services.agent.service import (
    RunFinished,
    RunNotFound,
    RunNotOpen,
    cancel_run,
    continue_run,
    find_run,
    get_run,
    run_id_for,
    settle_stale_runs,
    start_run,
)
from services.agent.store import RunStore, SqlRunStore, StoreUnavailable

logger = logging.getLogger("services.agent")


class RunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1, max_length=2000)
    # Optional: the same id on a retry returns the same run instead of a new one.
    client_request_id: str | None = Field(default=None, min_length=1, max_length=128)


class CancelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # The id the client sent when it started the run, which it knows before
    # the run answers.
    client_request_id: str = Field(min_length=1, max_length=128)


class MessageRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1, max_length=2000)


def error(status: int, code: str, message: str) -> JSONResponse:
    # Same body as every HW1/HW2 route: {"error": {"code", "message"}}.
    return JSONResponse(status_code=status, content={"error": {"code": code, "message": message}})


def create_app(
    settings: AgentSettings | None = None,
    store: RunStore | None = None,
    api_factory: Callable[[str], ExecutionApi] | None = None,
    session_api_factory: Callable[[Credential], ExecutionApi] | None = None,
    model_factory: Callable[[], Model] | None = None,
) -> FastAPI:
    """Tests pass their own store, API and model; production builds them from settings."""
    settings = settings or load_settings()
    limits = RunLimits(settings.max_steps, settings.max_seconds, settings.max_total_tokens)
    # Longer than the longest silence of a live run: a working run sends a
    # heartbeat before every model and tool call, and one tool makes at most
    # three API calls. So only a run cut off by a crash or an outage is ever
    # treated as interrupted (services/agent/service.py, STALE_AFTER).
    stale_after = timedelta(seconds=3 * settings.request_timeout_seconds + 60)

    if store is None:
        from app.db.session import get_sessionmaker

        store = SqlRunStore(get_sessionmaker())

    if api_factory is None:
        def api_factory(authorization: str) -> ExecutionApi:
            return HttpExecutionApi(settings.execution_api_url, authorization, settings.request_timeout_seconds,
                                    shared_storage=settings.shared_storage)

    if session_api_factory is None:
        # A browser session: the cookie and its CSRF token (services/agent/auth.py).
        def session_api_factory(credential: Credential) -> ExecutionApi:
            return HttpExecutionApi(settings.execution_api_url, credential, settings.request_timeout_seconds,
                                    shared_storage=settings.shared_storage)

    if model_factory is None:
        def model_factory() -> Model:
            # A new model object per run: a scripted model keeps its position.
            return build_model(settings.model_provider, settings.model_name, settings.anthropic_api_key,
                               settings.openai_api_key, settings.request_timeout_seconds)

    # Fail at startup, with a clear message, if the model is misconfigured.
    model_factory()

    # Runs that a crash left "running" are ended at startup, never run again.
    # If the database is down now, the same check happens when each run is read.
    try:
        settled = settle_stale_runs(store, stale_after)
        if settled:
            logger.warning("startup_settled_interrupted_runs count=%s", settled)
    except StoreUnavailable:
        logger.warning("startup_settle_skipped reason=database_unavailable")

    app = FastAPI(title="Project Review Agent", version="0.1.0")
    admission = Admission(settings.max_concurrent_runs)

    class Paused(Exception):
        pass

    def admit() -> None:
        # The operator's stop switch, checked on every run request. Reads of
        # existing runs stay available so users can still see their proposals.
        if controls.agent_paused():
            catalog.AGENT_REJECTED.inc(reason="paused")
            raise Paused()

    @app.middleware("http")
    async def correlate(request: Request, call_next):
        # Same rule as the API: a caller's X-Request-ID is kept only if it
        # looks like an id. The id is forwarded to the API on every call.
        request_id = events.request_id_from(request.headers.get("X-Request-ID"))
        token = events.current_request_id.set(request_id)
        # The API is told which HTTPS request its calls are for (services/agent/auth.py).
        origin_token = current_origin.set(origin_from(request.url.scheme, request.headers.get("host"),
                                                      request.client.host if request.client else None))
        watch = events.Stopwatch()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            response.headers["X-Request-ID"] = request_id
            return response
        finally:
            route = request.scope.get("route")
            events.emit("agent", "request_finished", method=request.method,
                        route=getattr(route, "path", None) or "unmatched", status=status,
                        duration_ms=watch.ms())
            events.current_request_id.reset(token)
            current_origin.reset(origin_token)

    def caller_api(
        request: Request,
        authorization: str | None = Header(default=None),
        x_csrf_token: str | None = Header(default=None),
    ) -> ExecutionApi:
        # The CLI sends Authorization; a browser sends the API's session
        # cookie, and on a POST also X-CSRF-Token (services/agent/auth.py).
        credential = credential_from(authorization, request.cookies, x_csrf_token)
        if credential is None:
            raise HTTPException(status_code=401)
        # api_factory keeps its original contract (the Authorization string),
        # so existing callers such as the CLI's test stack are unaffected.
        if credential.authorization is not None:
            api = api_factory(credential.authorization)
        else:
            api = session_api_factory(credential)
        check_csrf(credential, api, request.method)
        return api

    @app.exception_handler(HTTPException)
    async def handle_http(request: Request, exc: HTTPException) -> JSONResponse:
        if exc.status_code == 401:
            return error(401, "unauthenticated", "Sign in first: send your session cookie or Authorization")
        return error(exc.status_code, "http_error", str(exc.detail))

    @app.exception_handler(RequestValidationError)
    async def handle_validation(request: Request, exc: RequestValidationError) -> JSONResponse:
        return error(400, "invalid_request", "message is required (1-2000 characters); no other fields")

    @app.exception_handler(StoreUnavailable)
    async def handle_store(request: Request, exc: StoreUnavailable) -> JSONResponse:
        # Same shape as the API's database_unavailable. A run that was working
        # is settled as interrupted later; it is never run again automatically.
        return error(503, "database_unavailable",
                     "The agent's database is not available. Try again shortly; a run that was working "
                     "will show as interrupted and is not repeated.")

    @app.exception_handler(Exception)
    async def handle_unexpected(request: Request, exc: Exception) -> JSONResponse:
        # Anything else is a bug: a fixed message, and only the type in the log.
        logger.error("internal_error method=%s route=%s error=%s", request.method,
                     getattr(request.scope.get("route"), "path", "unmatched"), type(exc).__name__)
        return error(500, "internal_error",
                     "Internal error. Some steps may already have run: read the run, or check your waiting "
                     "proposals, before trying again.")

    @app.exception_handler(ApiError)
    async def handle_api(request: Request, exc: ApiError) -> JSONResponse:
        if exc.status == 401:
            return error(401, "unauthenticated", "Your sign-in is not valid. Sign in again.")
        return error(502, "execution_api_error", f"The execution API failed ({exc.code})")

    @app.exception_handler(RunNotFound)
    async def handle_not_found(request: Request, exc: RunNotFound) -> JSONResponse:
        return error(404, "not_found", "No such run")

    @app.exception_handler(Overloaded)
    async def handle_overloaded(request: Request, exc: Overloaded) -> JSONResponse:
        response = error(429, "overloaded", "The agent is busy. Retry in a few seconds with the same client_request_id.")
        response.headers["Retry-After"] = "5"
        return response

    @app.exception_handler(Paused)
    async def handle_paused(request: Request, exc: Paused) -> JSONResponse:
        return error(503, "agent_paused", "The agent is paused by the operator. Existing runs can still be read.")

    @app.exception_handler(CsrfFailed)
    async def handle_csrf(request: Request, exc: CsrfFailed) -> JSONResponse:
        return error(403, "csrf_failed",
                     "Send X-CSRF-Token with the value GET /v1/me returns for your session.")

    @app.exception_handler(RunFinished)
    async def handle_finished(request: Request, exc: RunFinished) -> JSONResponse:
        if exc.status == "awaiting_approval":
            return error(409, "conflict", "This run has finished and its proposal is waiting. Reject the proposal instead.")
        return error(409, "conflict", f"This run has already ended ({exc.status}); nothing is running.")

    @app.exception_handler(RunNotOpen)
    async def handle_not_open(request: Request, exc: RunNotOpen) -> JSONResponse:
        return error(409, "conflict", "This run is not waiting for an answer. Start a new run.")

    @app.get("/health")
    def health() -> dict[str, str]:
        # Liveness only: never calls the model or the API, so their outages do
        # not restart this process.
        return {"status": "ok"}

    @app.get("/health/ready")
    def ready() -> JSONResponse:
        # The API's readiness covers the database and schema it depends on.
        try:
            response = requests.get(f"{settings.execution_api_url}/health/ready", timeout=10)
            api_ok = response.status_code == 200
        except requests.RequestException:
            api_ok = False
        if not api_ok:
            return error(503, "not_ready", "The execution API is not ready")
        # This process has its own database role and URL, so check them too.
        ping = getattr(store, "ping", None)
        if ping is not None:
            try:
                ping()
            except Exception as exc:
                logger.error("readiness_failed reason=run_store error=%s", type(exc).__name__)
                return error(503, "not_ready", "The agent's run store is not reachable")
        return JSONResponse({"status": "ok", "model_provider": settings.model_provider})

    @app.get("/metrics", include_in_schema=False)
    def metrics() -> Response:
        # Counts and timings only. Keep port 8001 private, like the API's 8000.
        return Response(metrics_text("agent"), media_type=CONTENT_TYPE)

    @app.post("/v1/agent/runs", status_code=201)
    def create_run(body: RunRequest, api: ExecutionApi = Depends(caller_api)) -> JSONResponse:
        # A retry of an accepted request returns its run before admission, so
        # it is never refused with 429 (or 503 while paused): no new work runs.
        if body.client_request_id:
            existing = find_run(store, api, body.client_request_id, stale_after)
            if existing is not None:
                return JSONResponse(existing, status_code=200)
        admit()
        with admission.slot():
            run, created = start_run(store, api, model_factory(), body.message, limits, body.client_request_id,
                                     stale_after)
        return JSONResponse(run, status_code=201 if created else 200)

    @app.get("/v1/agent/runs/{run_id}")
    def read_run(run_id: str, api: ExecutionApi = Depends(caller_api)) -> dict[str, Any]:
        return get_run(store, api, run_id, stale_after)

    # Cancel needs no free slot and works while the agent is paused: it only
    # stops work.
    @app.post("/v1/agent/runs/cancel")
    def cancel_by_request_id(body: CancelRequest, api: ExecutionApi = Depends(caller_api)) -> dict[str, Any]:
        return cancel_run(store, api, run_id_for(api.whoami(), body.client_request_id), stale_after)

    @app.post("/v1/agent/runs/{run_id}/cancel")
    def cancel(run_id: str, api: ExecutionApi = Depends(caller_api)) -> dict[str, Any]:
        return cancel_run(store, api, run_id, stale_after)

    @app.post("/v1/agent/runs/{run_id}/messages")
    def add_message(run_id: str, body: MessageRequest, api: ExecutionApi = Depends(caller_api)) -> dict[str, Any]:
        admit()
        with admission.slot():
            return continue_run(store, api, model_factory(), run_id, body.message, limits, stale_after)

    return app

