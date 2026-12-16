"""Local, Slack-session-bound Dropbox connection prototype."""

import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

import dropbox
import requests
from authlib.integrations.requests_client import OAuth2Session
from authlib.oauth2.rfc6749 import OAuth2Error
from dropbox.exceptions import DropboxException
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse

from app.auth.connection_store import ConnectionStore, OAuthTransaction, ProviderConnection
from app.auth.crypto import CryptoError, TokenCipher, hash_state
from app.auth.deps import CurrentUser, get_api_user
from app.auth.provider_disconnect import disconnect
from app.auth.provider_oauth import require_csrf, save_provider_connection, session_hash
from app.auth.slack import current_session
from app.providers.dropbox.local_oauth import SCOPES
from app.providers.dropbox.revocation import revoke_dropbox

AUTHORIZATION_URL = "https://www.dropbox.com/oauth2/authorize"
TOKEN_URL = "https://api.dropboxapi.com/oauth2/token"
PROVIDER = "storage"


def oauth_client(request: Request) -> OAuth2Session:
    return OAuth2Session(
        client_id=request.app.state.dropbox_user_app_key,
        redirect_uri=request.app.state.dropbox_user_redirect_uri,
        token_endpoint_auth_method="none",
        code_challenge_method="S256",
        default_timeout=15,
    )


router = APIRouter(prefix="/v1", tags=["local user Dropbox"])


@router.post("/connections/dropbox/disconnect")
def disconnect_dropbox(
    request: Request, response: Response, user: CurrentUser = Depends(get_api_user)
) -> dict[str, str]:
    return disconnect(
        request, response, user, PROVIDER,
        lambda connection: revoke_dropbox(connection, request.app.state.dropbox_user_app_key),
    )


@router.post("/connections/dropbox/start")
def start_dropbox_connection(request: Request, response: Response) -> dict[str, str]:
    session = current_session(request)
    require_csrf(request, session.csrf_token)
    store: ConnectionStore = request.app.state.user_connection_store
    generation = store.lifecycle_generation(session.user_id, PROVIDER)
    state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(64)
    cipher = TokenCipher()
    try:
        encrypted = cipher.encrypt(verifier, session.user_id)
    except CryptoError:
        raise HTTPException(503, "Token encryption is not configured correctly.") from None
    client = oauth_client(request)
    try:
        url, _ = client.create_authorization_url(
            AUTHORIZATION_URL, state=state, code_verifier=verifier,
            token_access_type="offline", scope=" ".join(SCOPES),
        )
    finally:
        client.close()
    store.create_transaction(OAuthTransaction(
        state_hash=hash_state(state), provider=PROVIDER, user_id=session.user_id,
        session_hash=session_hash(request), verifier_encrypted=encrypted,
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
    ), generation)
    response.headers["Cache-Control"] = "no-store"
    return {"authorization_url": url}


@router.get("/auth/dropbox/callback")
def finish_dropbox_connection(request: Request) -> Response:
    session = current_session(request)
    state = request.query_params.get("state")
    if not state or len(state) > 256:
        raise HTTPException(400, "Invalid or expired Dropbox transaction.")
    store: ConnectionStore = request.app.state.user_connection_store
    transaction = store.consume_transaction(
        hash_state(state), PROVIDER, session.user_id, session_hash(request), datetime.now(UTC)
    )
    if transaction is None:
        raise HTTPException(400, "Invalid or expired Dropbox transaction.")
    code = request.query_params.get("code")
    if request.query_params.get("error") or not code or len(code) > 4096:
        raise HTTPException(400, "Dropbox authorization was not completed.")
    try:
        verifier = TokenCipher().decrypt(transaction.verifier_encrypted, session.user_id)
    except CryptoError:
        raise HTTPException(503, "Dropbox transaction could not be decrypted.") from None
    client = oauth_client(request)
    try:
        result: dict[str, Any] = client.fetch_token(
            TOKEN_URL, code=code, code_verifier=verifier, grant_type="authorization_code",
        )
    except (OAuth2Error, requests.RequestException, ValueError):
        raise HTTPException(502, "Dropbox authorization failed.") from None
    finally:
        client.close()
    refresh, account_id, scope = result.get("refresh_token"), result.get("account_id"), result.get("scope")
    if not isinstance(refresh, str) or not refresh or not isinstance(account_id, str) or not account_id:
        raise HTTPException(502, "Dropbox did not return the required credentials.")
    if not isinstance(scope, str) or not set(SCOPES).issubset(scope.split()):
        raise HTTPException(403, "Dropbox did not grant all required permissions.")
    dbx = dropbox.Dropbox(
        oauth2_refresh_token=refresh, app_key=request.app.state.dropbox_user_app_key,
        timeout=15, max_retries_on_error=0, max_retries_on_rate_limit=0,
    )
    try:
        account = dbx.users_get_current_account()
        if account.account_id != account_id:
            raise HTTPException(502, "Dropbox account verification failed.")
        name = account.name.display_name
    except (DropboxException, requests.RequestException):
        raise HTTPException(502, "Dropbox account verification failed.") from None
    finally:
        dbx.close()
    try:
        encrypted_refresh = TokenCipher().encrypt(refresh, session.user_id)
    except CryptoError:
        raise HTTPException(503, "Dropbox credentials could not be encrypted.") from None
    if current_session(request) != session:
        raise HTTPException(401, "Sign in required.")
    save_provider_connection(request, ProviderConnection(
        user_id=session.user_id, provider=PROVIDER, account_id=account_id,
        account_name=name, scopes=tuple(scope.split()),
        refresh_token_encrypted=encrypted_refresh, status="connected",
    ), transaction)
    response = RedirectResponse("/v1/connections?connected=dropbox", status_code=303)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@router.get("/connections/dropbox")
def dropbox_connection_status(request: Request, response: Response) -> dict[str, str]:
    session = current_session(request)
    store: ConnectionStore = request.app.state.user_connection_store
    connection = store.get_connection(session.user_id, PROVIDER)
    response.headers["Cache-Control"] = "no-store"
    if store.revocation_pending(session.user_id, PROVIDER):
        return {"status": "revocation_pending"}
    if connection is None:
        return {"status": "not_connected"}
    return {"status": connection.status, "account_name": connection.account_name}
