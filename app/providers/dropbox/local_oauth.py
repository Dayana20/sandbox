"""Single-process Dropbox connection for local development only."""

import ipaddress
import secrets
import threading
import time
from urllib.parse import urlsplit

import dropbox
import requests
from dropbox.exceptions import DropboxException
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from app.errors import StorageNotConfiguredError
from app.providers.dropbox.storage import DropboxStorage

SCOPES = (
    "account_info.read",
    "files.metadata.read",
    "files.metadata.write",
    "files.content.read",
    "files.content.write",
)


def is_local_request(request: Request) -> bool:
    if request.client is None:
        return False
    try:
        if not ipaddress.ip_address(request.client.host).is_loopback:
            return False
        host = urlsplit(f"//{request.headers.get('host', '')}").hostname
    except ValueError:
        return False
    if host not in ("localhost", "127.0.0.1", "::1"):
        return False
    slack_navigation = (
        getattr(request.app.state, "local_slack_store", None) is not None
        and request.method == "GET"
        and request.url.path in (
            "/v1/auth/slack/callback", "/v1/me", "/v1/connections",
            "/v1/auth/dropbox/callback", "/v1/connections/dropbox",
            "/v1/auth/calendar/callback", "/v1/connections/calendar",
            "/v1/auth/trello/callback", "/v1/connections/trello",
        )
        and request.headers.get("sec-fetch-mode", "").lower() == "navigate"
        and request.headers.get("sec-fetch-dest", "").lower() == "document"
    )
    if request.headers.get("sec-fetch-site", "").lower() == "cross-site" and not slack_navigation:
        return False
    origin = request.headers.get("origin")
    if origin is not None and origin != f"{request.url.scheme}://{request.headers.get('host')}":
        return False
    return True


class OAuthFinish(BaseModel):
    transaction: str = Field(min_length=1, max_length=128)
    code: str = Field(min_length=1, max_length=4096)


class LocalDropboxConnection:
    def __init__(self, app_key: str | None) -> None:
        self._app_key = app_key
        self._lock = threading.Lock()
        self._pending: tuple[str, float, dropbox.DropboxOAuth2FlowNoRedirect] | None = None
        self._connecting = False
        self._client: dropbox.Dropbox | None = None

    def start(self) -> dict[str, str]:
        if not self._app_key:
            raise HTTPException(503, "Configure DROPBOX_APP_KEY first.")
        with self._lock:
            if self._client is not None or self._connecting:
                raise HTTPException(409, "Already connected or connecting; restart to reconnect.")
            flow = dropbox.DropboxOAuth2FlowNoRedirect(
                self._app_key, token_access_type="offline", scope=list(SCOPES),
                use_pkce=True, timeout=15,
            )
            transaction = secrets.token_urlsafe(32)
            self._pending = (transaction, time.monotonic() + 300, flow)
            return {"transaction": transaction, "url": str(flow.start())}

    def finish(self, transaction: str, code: str) -> dict[str, str]:
        with self._lock:
            pending = self._pending
            if (
                pending is None
                or not secrets.compare_digest(pending[0], transaction)
                or pending[1] <= time.monotonic()
                or self._connecting
                or self._client is not None
            ):
                raise HTTPException(400, "Invalid or expired authorization transaction.")
            self._pending = None
            self._connecting = True
        try:
            flow = pending[2]
            try:
                result = flow.finish(code)
            except (requests.RequestException, ValueError, KeyError):
                raise HTTPException(400, "Dropbox authorization failed.") from None
            if not result.refresh_token or not result.account_id:
                raise HTTPException(502, "Dropbox did not return the required credentials.")
            scopes = result.scope.split() if isinstance(result.scope, str) else result.scope or []
            if not set(SCOPES).issubset(scopes):
                raise HTTPException(403, "Dropbox did not grant all required permissions.")
            client = dropbox.Dropbox(
                oauth2_refresh_token=result.refresh_token, app_key=self._app_key,
                timeout=15, max_retries_on_error=0, max_retries_on_rate_limit=0,
            )
            try:
                account = client.users_get_current_account()
            except (DropboxException, requests.RequestException):
                client.close()
                raise HTTPException(502, "Dropbox account verification failed.") from None
            if account.account_id != result.account_id:
                client.close()
                raise HTTPException(502, "Dropbox account verification failed.")
            with self._lock:
                self._client = client
            return {"status": "connected", "name": str(account.name.display_name)}
        finally:
            with self._lock:
                self._connecting = False

    def get_storage(self) -> DropboxStorage:
        with self._lock:
            client = self._client
        if client is None:
            raise StorageNotConfiguredError("Connect Dropbox using the local OAuth CLI first.")
        return DropboxStorage(client)

    def close(self) -> None:
        with self._lock:
            client = self._client
            self._client = None
            self._pending = None
        if client is not None:
            client.close()


local_router = APIRouter(prefix="/local/dropbox", include_in_schema=False)


@local_router.post("/start")
def start_local_oauth(request: Request) -> dict[str, str]:
    return request.app.state.local_dropbox_connection.start()


@local_router.post("/finish")
def finish_local_oauth(request: Request, body: OAuthFinish) -> dict[str, str]:
    return request.app.state.local_dropbox_connection.finish(body.transaction, body.code)
