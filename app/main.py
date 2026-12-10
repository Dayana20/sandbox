import logging
import ipaddress
import re
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import OperationalError
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.sessions import SessionMiddleware

from app.api.router import api_router, legacy_router
from app.auth.errors import AuthError
from app.core.config import settings
from app.dependencies import get_document_storage
from app.errors import (
    FileConflictError,
    FileNotFoundError,
    FileTooLargeError,
    IdempotencyError,
    InvalidOperationError,
    InvalidRequestError,
    PermissionDeniedError,
    ProviderError,
    ProviderUnavailableError,
    StorageError,
    StorageNotConfiguredError,
    WritesPausedError,
)
from app.observability import catalog
from app.observability.events import release
from app.observability.http import record_request

from cloud_storage_api import ConflictError



logger = logging.getLogger(__name__)
request_logger = logging.getLogger("app.requests")
access_logger = logging.getLogger("app.access")
# Uvicorn leaves the root logger at WARNING and gives it no INFO handler, so
# this line would never show up in the container. The handler below prints it.
# It still propagates, which is how the tests see it; the root logger does
# not print INFO, so the container does not get a second copy.
if not access_logger.handlers:
    _access_handler = logging.StreamHandler()
    _access_handler.setFormatter(logging.Formatter("%(message)s"))
    access_logger.addHandler(_access_handler)
access_logger.setLevel(logging.INFO)

REQUEST_ID_HEADER = "X-Request-ID"

# A caller may send its own id, and we echo it back. Only this shape is
# written to a log: anything else (a path, a token, a newline) is dropped
# and we generate our own, so a header cannot smuggle data into the logs.
_SAFE_REQUEST_ID = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
_DOMAIN_LABEL = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")


def production_auth_host(origin: str) -> str:
    try:
        parsed = urlsplit(origin)
        hostname = parsed.hostname
        port = parsed.port
    except ValueError:
        raise RuntimeError("Production authentication origin is invalid.") from None
    if (
        parsed.scheme != "https" or not hostname or port not in (None, 443)
        or parsed.path not in ("", "/") or parsed.query or parsed.fragment
        or parsed.username or parsed.password
    ):
        raise RuntimeError("Production authentication origin must be an HTTPS origin.")
    try:
        public_host = ipaddress.ip_address(hostname).is_global
    except ValueError:
        labels = hostname.split(".")
        public_host = (
            len(hostname) <= 253 and len(labels) >= 2
            and all(_DOMAIN_LABEL.fullmatch(label) for label in labels)
            and any(char.isalpha() for char in labels[-1])
        )
    if not public_host:
        raise RuntimeError("Production authentication origin must use a public host.")
    return hostname


def request_id_for(request: Request) -> str:
    supplied = request.headers.get(REQUEST_ID_HEADER, "")
    if _SAFE_REQUEST_ID.fullmatch(supplied):
        return supplied
    return uuid.uuid4().hex


def silence_uvicorn_access_log() -> None:
    """Stop uvicorn printing the raw URL, query string included.

    `app.access` replaces that line. Uvicorn configures its loggers before it
    imports the app, so disabling the logger here (at import) sticks. The
    lifespan hook does it again in case a reload reconfigures logging.
    """
    logging.getLogger("uvicorn.access").disabled = True


silence_uvicorn_access_log()

# Every error the API returns: exception -> (HTTP status, error code)
ERRORS: dict[type[StorageError], tuple[int, str]] = {
    InvalidRequestError: (400, "invalid_request"),
    PermissionDeniedError: (403, "permission_denied"),
    FileNotFoundError: (404, "not_found"),
    FileConflictError: (409, "conflict"),
    FileTooLargeError: (413, "file_too_large"),
    InvalidOperationError: (422, "invalid_operation"),
    ProviderError: (502, "provider_error"),
    ProviderUnavailableError: (503, "provider_unavailable"),
    StorageNotConfiguredError: (503, "provider_not_configured"),
    WritesPausedError: (503, "writes_paused"),
}


def error_response(
    request: Request,
    status: int,
    code: str,
    message: str,
    provider: bool,
) -> JSONResponse:
    """
        Build the error body and log one line about the failed request.

        The log has the operation, error code, HTTP status, whether the
        storage provider was involved, and the request id. It does not log
        the error message, query values, request body or any credentials.
    """
    route = request.scope.get("route")
    operation = getattr(route, "name", None) or request.url.path
    request_id = getattr(request.state, "request_id", None)

    # 5xx means the request could not be completed on our side or the
    # provider's. 4xx is a problem with the request itself.
    level = logging.ERROR if status >= 500 else logging.WARNING
    request_logger.log(
        level,
        "request_failed operation=%s error=%s status=%s provider=%s request_id=%s release=%s",
        operation,
        code,
        status,
        "yes" if provider else "no",
        request_id,
        release(),
        extra={
            "operation": operation,
            "error_code": code,
            "status": status,
            "provider": provider,
            "request_id": request_id,
        },
    )

    return JSONResponse(
        status_code=status,
        content={
            "error": {
                "code": code,
                "message": message,
            }
        },
    )


def provider_involved(exc: StorageError) -> bool:
    # Provider code raises our errors `from` the provider exception (see
    # AGENTS.md), so a cause means the provider was called and failed.
    # Errors from our own checks, like a bad path, have no cause.
    if isinstance(exc, (ProviderError, StorageNotConfiguredError)):
        return True
    return exc.__cause__ is not None


def create_app() -> FastAPI:
    if settings.auth_mode == "dev" and settings.env == "production":
        raise RuntimeError("Dev authentication is not allowed in production")

    if settings.local_auth_database and (
        not settings.local_slack_sign_in or settings.env != "development"
    ):
        raise RuntimeError("Local database authentication requires local Slack sign-in.")

    if settings.local_dropbox_oauth and (
        settings.env != "development" or settings.redis_url
    ):
        raise RuntimeError("Local Dropbox OAuth requires development and no Redis")

    if settings.local_slack_sign_in:
        redirect = urlsplit(settings.slack_redirect_uri or "")
        workspace_ids = frozenset(
            item.strip() for item in settings.slack_allowed_workspace_ids.split(",") if item.strip()
        )
        if (
            settings.env != "development"
            or not workspace_ids
            or not settings.slack_client_id
            or not settings.slack_client_secret
            or not settings.slack_session_secret
            or len(settings.slack_session_secret) < 32
            or redirect.scheme not in ("http", "https")
            or redirect.hostname not in ("localhost", "127.0.0.1", "::1")
            or redirect.path != "/v1/auth/slack/callback"
            or redirect.query
            or redirect.fragment
            or redirect.username
            or redirect.password
        ):
            raise RuntimeError(
                "Local Slack sign-in requires development, Slack credentials, "
                "at least one allowed workspace ID, a session secret of at least "
                "32 characters, and a loopback callback URL."
            )

    if (
        settings.production_user_dropbox_oauth
        or settings.production_user_trello_oauth
        or settings.production_user_calendar_oauth
    ) and (
        not settings.production_slack_sign_in
    ):
        raise RuntimeError("Production provider OAuth requires production Slack sign-in.")

    if settings.production_slack_sign_in:
        production_host = production_auth_host(settings.production_auth_origin)
        workspace_ids = frozenset(
            item.strip() for item in settings.slack_allowed_workspace_ids.split(",") if item.strip()
        )
        try:
            redirect = urlsplit(settings.slack_redirect_uri or "")
            database_backend = make_url(settings.database_url).get_backend_name()
            redirect_port = redirect.port
        except (ArgumentError, ValueError):
            raise RuntimeError("Production Slack sign-in configuration is invalid.") from None
        if (
            settings.env != "production"
            or settings.auth_mode != "session"
            or settings.local_slack_sign_in
            or settings.local_auth_database
            or database_backend != "postgresql"
            or not workspace_ids
            or not settings.slack_client_id
            or not settings.slack_client_secret
            or not settings.slack_session_secret
            or len(settings.slack_session_secret) < 32
            or redirect.scheme != "https"
            or redirect.hostname != production_host
            or redirect_port not in (None, 443)
            or redirect.path != "/v1/auth/slack/callback"
            or redirect.query
            or redirect.fragment
            or redirect.username
            or redirect.password
        ):
            raise RuntimeError(
                "Production Slack sign-in requires production session mode, PostgreSQL, "
                "Slack credentials, allowed workspace IDs, a session secret of at least "
                "32 characters, and the configured HTTPS production callback."
            )
        from app.auth.crypto import CryptoError, TokenCipher

        try:
            TokenCipher().encrypt("configuration-check", "configuration-check")
        except CryptoError:
            raise RuntimeError("Production Slack token encryption key is missing or invalid.") from None

        for enabled, callback, path, credentials in (
            (settings.production_user_dropbox_oauth, settings.dropbox_user_redirect_uri,
             "/v1/auth/dropbox/callback", (settings.dropbox_app_key,)),
            (settings.production_user_trello_oauth, settings.trello_user_redirect_uri,
             "/v1/auth/trello/callback", (settings.trello_api_key, settings.trello_app_secret)),
            (settings.production_user_calendar_oauth, settings.google_calendar_redirect_uri,
             "/v1/auth/calendar/callback", (settings.google_client_id, settings.google_client_secret)),
        ):
            if not enabled:
                continue
            try:
                provider_redirect = urlsplit(callback or "")
                valid_port = provider_redirect.port in (None, 443)
            except ValueError:
                raise RuntimeError("Production provider callback is invalid.") from None
            if (
                not all(credentials)
                or provider_redirect.scheme != "https"
                or provider_redirect.hostname != production_host
                or not valid_port
                or provider_redirect.path != path
                or provider_redirect.query or provider_redirect.fragment
                or provider_redirect.username or provider_redirect.password
            ):
                raise RuntimeError(
                    "Production provider OAuth requires credentials and an exact "
                    "HTTPS callback on the configured production origin."
                )

        if settings.production_user_calendar_oauth:
            try:
                ipaddress.ip_address(production_host)
            except ValueError:
                pass
            else:
                raise RuntimeError("Production Google Calendar OAuth requires a hostname, not an IP address.")

    if settings.local_user_dropbox_oauth:
        redirect = urlsplit(settings.dropbox_user_redirect_uri or "")
        slack_redirect = urlsplit(settings.slack_redirect_uri or "")
        if (
            not settings.local_slack_sign_in
            or settings.env != "development"
            or settings.local_dropbox_oauth
            or not settings.dropbox_app_key
            or redirect.scheme != "https"
            or redirect.hostname not in ("localhost", "127.0.0.1", "::1")
            or (redirect.scheme, redirect.hostname, redirect.port)
            != (slack_redirect.scheme, slack_redirect.hostname, slack_redirect.port)
            or redirect.path != "/v1/auth/dropbox/callback"
            or redirect.query
            or redirect.fragment
            or redirect.username
            or redirect.password
        ):
            raise RuntimeError(
                "Local user Dropbox OAuth requires Slack sign-in, a Dropbox app key, "
                "an HTTPS callback on the Slack origin, and the shared Dropbox mode disabled."
            )

    if settings.local_user_calendar_oauth:
        redirect = urlsplit(settings.google_calendar_redirect_uri or "")
        slack_redirect = urlsplit(settings.slack_redirect_uri or "")
        if (
            not settings.local_slack_sign_in
            or settings.env != "development"
            or settings.local_dropbox_oauth
            or not settings.google_client_id
            or not settings.google_client_secret
            or redirect.scheme != "https"
            or redirect.hostname not in ("localhost", "127.0.0.1", "::1")
            or (redirect.scheme, redirect.hostname, redirect.port)
            != (slack_redirect.scheme, slack_redirect.hostname, slack_redirect.port)
            or redirect.path != "/v1/auth/calendar/callback"
            or redirect.query
            or redirect.fragment
            or redirect.username
            or redirect.password
        ):
            raise RuntimeError(
                "Local user calendar OAuth requires Slack sign-in, Google client credentials, "
                "an HTTPS callback on the Slack origin, and the shared Dropbox mode disabled."
            )

    if settings.local_user_trello_oauth:
        redirect = urlsplit(settings.trello_user_redirect_uri or "")
        slack_redirect = urlsplit(settings.slack_redirect_uri or "")
        if (
            not settings.local_slack_sign_in
            or settings.env != "development"
            or settings.local_dropbox_oauth
            or not settings.trello_api_key
            or not settings.trello_app_secret
            or redirect.scheme != "https"
            or redirect.hostname not in ("localhost", "127.0.0.1", "::1")
            or (redirect.scheme, redirect.hostname, redirect.port)
            != (slack_redirect.scheme, slack_redirect.hostname, slack_redirect.port)
            or redirect.path != "/v1/auth/trello/callback"
            or redirect.query
            or redirect.fragment
            or redirect.username
            or redirect.password
        ):
            raise RuntimeError(
                "Local Trello OAuth requires Slack sign-in, a Trello key and app secret, "
                "an HTTPS callback on the Slack origin, and the shared Dropbox mode disabled."
            )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        silence_uvicorn_access_log()
        try:
            yield
        finally:
            connection = getattr(app.state, "local_dropbox_connection", None)
            if connection is not None:
                connection.close()

    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        # Served by app.api.routes.docs_page, which adds the gateway login
        # the default page cannot send. The OpenAPI document is unchanged.
        docs_url=None,
        lifespan=lifespan,
    )
    app.state.local_auth_database = settings.local_auth_database
    app.state.production_slack_sign_in = settings.production_slack_sign_in
    app.state.user_trello_workflows = (
        settings.production_slack_sign_in or settings.local_user_trello_oauth
    )

    app.include_router(api_router)
    # Any container on the API's networks (the agent's included) reaches the API without the gateway, so a
    # route that only the gateway's login protects is not mounted at all with production sign-in.
    if not settings.production_slack_sign_in or settings.legacy_shared_routes:
        app.include_router(legacy_router)

    if settings.local_slack_sign_in or settings.production_slack_sign_in:
        from app.auth.slack import LocalSlackStore, create_slack_oauth, router as slack_router

        app.state.slack_allowed_workspace_ids = workspace_ids
        assert settings.slack_client_id is not None
        assert settings.slack_client_secret is not None
        assert settings.slack_session_secret is not None
        app.add_middleware(
            SessionMiddleware,
            secret_key=settings.slack_session_secret,
            session_cookie="local_slack_oauth",
            same_site="lax",
            max_age=300,
            https_only=urlsplit(settings.slack_redirect_uri or "").scheme == "https",
        )
        if settings.local_auth_database or settings.production_slack_sign_in:
            from app.auth.database_slack_store import DatabaseSlackStore
            from app.db.session import get_sessionmaker

            app.state.local_slack_store = DatabaseSlackStore(get_sessionmaker())
            app.state.cli_credential_store = app.state.local_slack_store
            from app.auth.cli import router as cli_router
            from app.auth.cli_oauth_routes import router as cli_oauth_router
            from app.auth.cli_oauth_store import CliOAuthStore

            app.state.cli_oauth_store = CliOAuthStore(get_sessionmaker())
            app.include_router(cli_router)
            app.include_router(cli_oauth_router)

            # The Slack bot (clients/slack): only with both secrets, never half-configured.
            if settings.slack_signing_secret or settings.slack_bot_api_secret:
                if (
                    not settings.slack_signing_secret
                    or len(settings.slack_signing_secret) < 16
                    or not settings.slack_bot_api_secret
                    or len(settings.slack_bot_api_secret) < 32
                ):
                    raise RuntimeError(
                        "The Slack bot needs SLACK_SIGNING_SECRET and SLACK_BOT_API_SECRET "
                        "(at least 32 characters)"
                    )
                from app.auth.slack_bot import SlackBotTokens, router as slack_bot_router

                redirect = urlsplit(settings.slack_redirect_uri or "")
                app.state.slack_signing_secret = settings.slack_signing_secret
                app.state.slack_bot_api_secret = settings.slack_bot_api_secret
                app.state.slack_bot_tokens = SlackBotTokens(get_sessionmaker())
                app.state.slack_sign_in_url = f"{redirect.scheme}://{redirect.netloc}/v1/auth/slack/start"
                app.include_router(slack_bot_router)
        else:
            app.state.local_slack_store = LocalSlackStore()
        app.state.slack_oauth = create_slack_oauth(
            settings.slack_client_id, settings.slack_client_secret
        )
        app.state.slack_redirect_uri = settings.slack_redirect_uri
        app.state.slack_secure_cookie = urlsplit(settings.slack_redirect_uri or "").scheme == "https"
        app.include_router(slack_router)

    if (
        settings.local_user_dropbox_oauth
        or settings.local_user_calendar_oauth
        or settings.local_user_trello_oauth
        or settings.production_slack_sign_in
    ):
        if settings.local_auth_database or settings.production_slack_sign_in:
            from app.auth.database_connection_store import DatabaseConnectionStore
            from app.db.session import get_sessionmaker

            app.state.user_connection_store = DatabaseConnectionStore(get_sessionmaker())
        else:
            from app.auth.connection_store import LocalConnectionStore

            app.state.user_connection_store = LocalConnectionStore()

    if settings.local_user_dropbox_oauth or settings.production_user_dropbox_oauth:
        from app.providers.dropbox.user_oauth import router as user_dropbox_router

        app.state.dropbox_user_app_key = settings.dropbox_app_key
        app.state.dropbox_user_redirect_uri = settings.dropbox_user_redirect_uri
        app.include_router(user_dropbox_router)

    if settings.local_user_calendar_oauth or settings.production_user_calendar_oauth:
        from app.integrations.google_calendar_oauth import router as calendar_oauth_router

        app.state.google_calendar_client_id = settings.google_client_id
        app.state.google_calendar_client_secret = settings.google_client_secret
        app.state.google_calendar_redirect_uri = settings.google_calendar_redirect_uri
        app.include_router(calendar_oauth_router)

    if settings.local_user_trello_oauth or settings.production_user_trello_oauth:
        from app.integrations.trello_oauth import router as trello_oauth_router
        from app.integrations.trello_oauth import suppress_sensitive_oauth_debug_logs

        suppress_sensitive_oauth_debug_logs()
        app.state.trello_user_app_key = settings.trello_api_key
        app.state.trello_user_app_secret = settings.trello_app_secret
        app.state.trello_user_redirect_uri = settings.trello_user_redirect_uri
        app.include_router(trello_oauth_router)

    if (
        settings.local_user_dropbox_oauth or settings.production_user_dropbox_oauth
        or settings.local_user_calendar_oauth or settings.production_user_calendar_oauth
        or settings.local_user_trello_oauth or settings.production_user_trello_oauth
    ):
        from app.integrations.connections_page import router as connections_page_router

        app.include_router(connections_page_router)
        app.state.connections_page = True

    if app.state.user_trello_workflows:
        from app.integrations.trello_picker import router as trello_picker_router

        app.include_router(trello_picker_router)

    if settings.local_dropbox_oauth:
        from app.providers.dropbox.local_oauth import LocalDropboxConnection, local_router

        connection = LocalDropboxConnection(settings.dropbox_app_key)
        app.state.local_dropbox_connection = connection
        app.dependency_overrides[get_document_storage] = connection.get_storage
        app.include_router(local_router)

    if settings.local_dropbox_oauth or settings.local_slack_sign_in:
        @app.middleware("http")
        async def restrict_local_server(request: Request, call_next):
            from app.providers.dropbox.local_oauth import is_local_request

            if not is_local_request(request):
                return JSONResponse(
                    status_code=403,
                    content={"error": {"code": "forbidden", "message": "Local access only."}},
                )
            if (
                settings.local_slack_sign_in
                and urlsplit(settings.slack_redirect_uri or "").scheme == "https"
                and request.url.scheme != "https"
            ):
                return JSONResponse(
                    status_code=403,
                    content={"error": {"code": "forbidden", "message": "HTTPS required."}},
                )
            return await call_next(request)

    if settings.production_slack_sign_in:
        @app.middleware("http")
        async def require_production_slack_https(request: Request, call_next):
            path = request.url.path
            if (
                path in ("/v1/me", "/v1/whoami", "/v1/auth/logout",
                         "/v1/auth/slack/start", "/v1/auth/slack/callback")
                or path == "/v1/workflows"
                or path in ("/v1/trello-picker", "/v1/connections/trello/lists", "/v1/projects")
                or path.startswith((
                    "/v1/connections/", "/v1/auth/dropbox/", "/v1/auth/trello/",
                    "/v1/auth/calendar/", "/v1/auth/cli"
                ))
                or path.startswith(("/v1/workflows/", "/v1/proposals/"))
            ) and (
                request.url.scheme != "https"
                or request.url.hostname != production_host
                or request.url.port not in (None, 443)
            ):
                return JSONResponse(
                    status_code=403,
                    content={"error": {"code": "forbidden", "message": "Production HTTPS origin required."}},
                )
            return await call_next(request)

    @app.exception_handler(AuthError)
    async def handle_auth_error(request: Request, exc: AuthError):
        return error_response(
            request, exc.status_code, exc.code, exc.message, provider=False
        )

    from app.auth.crypto import CryptoError

    @app.exception_handler(CryptoError)
    async def handle_crypto_error(request: Request, exc: CryptoError):
        return error_response(
            request, 503, "auth_crypto_unavailable",
            "Authentication encryption is unavailable.", provider=False,
        )

    @app.middleware("http")
    async def prevent_cli_oauth_caching(request: Request, call_next):
        response = await call_next(request)
        if request.url.path in {
            "/v1/auth/cli/authorize", "/v1/auth/cli/consent", "/v1/auth/cli/approve",
            "/v1/auth/cli/token", "/v1/auth/cli/revoke",
        }:
            response.headers["Cache-Control"] = "no-store"
            response.headers["Pragma"] = "no-cache"
            response.headers["Referrer-Policy"] = "no-referrer"
        return response

    # The Slack bot calls the API directly only for its token exchange; everything
    # else it sends goes through the HTTPS gateway. A request from its internal
    # address to any other route is refused before routing, so that connection
    # cannot reach a route only the gateway's login protects (e.g. /files).
    # Exact addresses only; uvicorn trusts no forwarded header from them.
    token_exchange_peers: set[str] = set()
    for item in settings.slack_bot_peer_addresses.split(","):
        if item.strip():
            try:
                token_exchange_peers.add(str(ipaddress.ip_address(item.strip())))
            except ValueError:
                raise RuntimeError("SLACK_BOT_PEER_ADDRESSES must list exact IP addresses.") from None
    if token_exchange_peers:
        @app.middleware("http")
        async def token_exchange_only(request: Request, call_next):
            client = request.client.host if request.client else None
            if client in token_exchange_peers and not (
                request.method == "POST" and request.url.path == "/v1/auth/slack/bot-token"
            ):
                return JSONResponse(
                    status_code=403,
                    content={"error": {"code": "forbidden",
                                       "message": "This address may only exchange Slack requests for tokens."}},
                )
            return await call_next(request)

    # Give every request an id so a failure in the logs can be matched to
    # the response the caller got. A caller can send its own X-Request-ID.
    @app.middleware("http")
    async def add_request_id(request: Request, call_next):
        request_id = request_id_for(request)
        request.state.request_id = request_id

        response = await call_next(request)
        response.headers[REQUEST_ID_HEADER] = request_id
        return response

    # Registered after add_request_id, so this runs first: it times the whole
    # request and logs once the id has been set. The route is the matched
    # template (`/files/download`), never the query string, so a document
    # path, a token or a request body cannot appear here.
    @app.middleware("http")
    async def log_request(request: Request, call_next):
        started = time.perf_counter()
        response = None
        catalog.API_IN_FLIGHT.add(1, service="api")
        try:
            response = await call_next(request)
            return response
        finally:
            catalog.API_IN_FLIGHT.add(-1, service="api")
            elapsed = time.perf_counter() - started
            route = request.scope.get("route")
            route_path = getattr(route, "path", None) or "unmatched"
            status = response.status_code if response is not None else 500
            access_logger.info(
                "request method=%s route=%s status=%s duration_ms=%.0f request_id=%s release=%s",
                request.method,
                route_path,
                status,
                elapsed * 1000,
                getattr(request.state, "request_id", None) or "-",
                release(),
            )
            # Same values as the access line: the route template, never the URL.
            record_request(request.method, route_path, status, elapsed)

    @app.exception_handler(StorageError)
    async def handle_storage_error(
        request: Request,
        exc: StorageError,
    ):
        status, code = ERRORS.get(type(exc), (502, "provider_error"))

        return error_response(
            request,
            status,
            code,
            str(exc),
            provider_involved(exc),
        )

    # FastAPI rejects badly typed input (e.g. a number where a string is
    # expected) with its own 422 body. Return our 400 error shape instead.
    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        request: Request,
        exc: RequestValidationError,
    ):
        first = exc.errors()[0]

        # A body that isn't JSON at all has no field name, only a character
        # position, which made the message read "1: JSON decode error".
        if first["type"] == "json_invalid":
            message = "request body is not valid JSON"
        else:
            field = ".".join(str(part) for part in first["loc"][1:]) or "request"
            message = f"{field}: {first['msg']}"

        return error_response(
            request,
            400,
            "invalid_request",
            message,
            provider=False,
        )

    # FastAPI answers an unknown URL (404) or a wrong method (405) itself,
    # with {"detail": "..."}. Return our error shape instead, so a caller
    # never has to handle two formats.
    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(
        request: Request,
        exc: StarletteHTTPException,
    ):
        route = f"{request.method} {request.url.path}"

        if exc.status_code == 404:
            code, message = "not_found", f"No such endpoint: {route}"
        elif exc.status_code == 405:
            code, message = "method_not_allowed", f"Method not allowed: {route}"
        else:
            code, message = "http_error", str(exc.detail)

        response = error_response(request, exc.status_code, code, message, provider=False)
        # Keeps the Allow header FastAPI sets on a 405
        if exc.headers:
            response.headers.update(exc.headers)
        return response

    # Anything not handled above is a bug. Return a fixed message so the
    # caller never sees the exception text, and keep the detail in the log.
    @app.exception_handler(Exception)
    async def handle_unexpected_error(
        request: Request,
        exc: Exception,
    ):
        # Method, path and exception type only. No query string, headers,
        # body or exception message, which may hold paths or secrets.
        logger.error(
            "internal_error method=%s path=%s status=500 error=%s request_id=%s release=%s",
            request.method,
            request.url.path,
            type(exc).__name__,
            getattr(request.state, "request_id", None),
            release(),
        )

        return JSONResponse(
            status_code=500,
            content={
                "error": {
                    "code": "internal_error",
                    "message": "Internal server error",
                }
            },
        )

    # The workflow database is down or unreachable. A 503 the caller can
    # retry, never a 500, and never a partial success: no provider write runs
    # without its database record (app/workflows/engine.py).
    @app.exception_handler(OperationalError)
    async def handle_database_unavailable(
        request: Request,
        exc: OperationalError,
    ):
        logger.error(
            "database_unavailable method=%s path=%s status=503 request_id=%s",
            request.method,
            request.url.path,
            getattr(request.state, "request_id", None),
        )
        return JSONResponse(
            status_code=503,
            content={
                "error": {
                    "code": "database_unavailable",
                    "message": "The service database is unavailable; try again shortly",
                }
            },
        )

    # Idempotency-Key problems. Each error carries its own status and code,
    # and a fixed message that never shows Redis details or the caller's key.
    # They are not StorageErrors, so they are not in ERRORS. Registered for
    # the base class, this handler is chosen before the catch-all above, so
    # they never become a 500. provider=False: the provider was not asked
    # (or not asked again), even when the error was raised from a Redis one.
    @app.exception_handler(IdempotencyError)
    async def handle_idempotency_error(
        request: Request,
        exc: IdempotencyError,
    ):
        return error_response(
            request,
            exc.status_code,
            exc.code,
            exc.message,
            provider=False,
        )

    # specific for Move which can raise a ConflictError from the shared contract
    @app.exception_handler(ConflictError)
    async def handle_contract_conflict(request: Request, exc: ConflictError):
        return error_response(
            request, 409, "conflict", str(exc), provider=True
        )
    return app


app = create_app()
