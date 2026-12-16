"""User-scoped Google Calendar connection routes."""

import secrets
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Any

import requests
from authlib.integrations.requests_client import OAuth2Session
from authlib.oauth2.rfc6749 import OAuth2Error
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from google.auth.exceptions import GoogleAuthError
from google.auth.transport.requests import Request as GoogleRequest
from google.oauth2 import id_token

from app.auth.connection_store import ConnectionStore, OAuthTransaction, ProviderConnection
from app.auth.crypto import CryptoError, TokenCipher, hash_state
from app.auth.deps import CurrentUser, get_api_user
from app.auth.provider_disconnect import disconnect
from app.auth.provider_oauth import require_csrf, save_provider_connection, session_hash
from app.auth.slack import current_session

PROVIDER = "calendar"
CALENDAR_SCOPE = "https://www.googleapis.com/auth/calendar.events"
AUTHORIZATION_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
SCOPES = ("openid", "email", CALENDAR_SCOPE)


def oauth_client(request: Request) -> OAuth2Session:
    return OAuth2Session(
        client_id=request.app.state.google_calendar_client_id,
        client_secret=request.app.state.google_calendar_client_secret,
        redirect_uri=request.app.state.google_calendar_redirect_uri,
        token_endpoint_auth_method="client_secret_post",
        code_challenge_method="S256",
        default_timeout=15,
    )


router = APIRouter(prefix="/v1", tags=["user Google Calendar"])


@router.post("/connections/calendar/disconnect")
def disconnect_calendar(
    request: Request, response: Response, user: CurrentUser = Depends(get_api_user)
) -> dict[str, str]:
    return disconnect(request, response, user, PROVIDER, None)


@router.post("/connections/calendar/start")
def start_calendar_connection(request: Request, response: Response) -> dict[str, str]:
    session = current_session(request)
    require_csrf(request, session.csrf_token)
    store: ConnectionStore = request.app.state.user_connection_store
    generation = store.lifecycle_generation(session.user_id, PROVIDER)
    state, verifier, nonce = (secrets.token_urlsafe(32), secrets.token_urlsafe(64),
                              secrets.token_urlsafe(32))
    try:
        encrypted = TokenCipher().encrypt(verifier, session.user_id)
    except CryptoError:
        raise HTTPException(503, "Token encryption is not configured correctly.") from None
    client = oauth_client(request)
    try:
        url, _ = client.create_authorization_url(
            AUTHORIZATION_URL, state=state, code_verifier=verifier, nonce=nonce,
            scope=" ".join(SCOPES), access_type="offline", prompt="consent",
        )
    finally:
        client.close()
    store.create_transaction(OAuthTransaction(
        state_hash=hash_state(state), provider=PROVIDER, user_id=session.user_id,
        session_hash=session_hash(request), verifier_encrypted=encrypted,
        nonce_hash=hash_state(nonce), expires_at=datetime.now(UTC) + timedelta(minutes=5),
    ), generation)
    response.headers["Cache-Control"] = "no-store"
    return {"authorization_url": url}


@router.get("/auth/calendar/callback")
def finish_calendar_connection(request: Request) -> Response:
    session = current_session(request)
    state = request.query_params.get("state")
    if not state or len(state) > 256:
        raise HTTPException(400, "Invalid or expired calendar transaction.")
    store: ConnectionStore = request.app.state.user_connection_store
    transaction = store.consume_transaction(
        hash_state(state), PROVIDER, session.user_id, session_hash(request), datetime.now(UTC)
    )
    if transaction is None:
        raise HTTPException(400, "Invalid or expired calendar transaction.")
    code = request.query_params.get("code")
    if request.query_params.get("error") or not code or len(code) > 4096:
        raise HTTPException(400, "Google authorization was not completed.")
    try:
        verifier = TokenCipher().decrypt(transaction.verifier_encrypted, session.user_id)
    except CryptoError:
        raise HTTPException(503, "Calendar transaction could not be decrypted.") from None
    client = oauth_client(request)
    try:
        result: dict[str, Any] = client.fetch_token(
            TOKEN_URL, code=code, code_verifier=verifier, grant_type="authorization_code",
        )
    except (OAuth2Error, requests.RequestException, ValueError):
        raise HTTPException(502, "Google authorization failed.") from None
    finally:
        client.close()
    refresh, scope, identity_token = (
        result.get("refresh_token"), result.get("scope"), result.get("id_token")
    )
    if not isinstance(refresh, str) or not refresh or not isinstance(identity_token, str):
        raise HTTPException(502, "Google did not return the required credentials.")
    if not isinstance(scope, str) or CALENDAR_SCOPE not in scope.split():
        raise HTTPException(403, "Google did not grant calendar permissions.")
    try:
        claims = id_token.verify_oauth2_token(
            identity_token, partial(GoogleRequest(), timeout=10),
            request.app.state.google_calendar_client_id,
        )
    except (ValueError, GoogleAuthError, requests.RequestException):
        raise HTTPException(502, "Google account verification failed.") from None
    nonce, account_id, email = claims.get("nonce"), claims.get("sub"), claims.get("email")
    if (
        not isinstance(nonce, str) or transaction.nonce_hash is None
        or not secrets.compare_digest(hash_state(nonce), transaction.nonce_hash)
        or not isinstance(account_id, str) or not account_id
        or not isinstance(email, str) or not email
        or claims.get("email_verified") is not True
    ):
        raise HTTPException(502, "Google account verification failed.")
    try:
        encrypted_refresh = TokenCipher().encrypt(refresh, session.user_id)
    except CryptoError:
        raise HTTPException(503, "Calendar credentials could not be encrypted.") from None
    if current_session(request) != session:
        raise HTTPException(401, "Sign in required.")
    save_provider_connection(request, ProviderConnection(
        user_id=session.user_id, provider=PROVIDER, account_id=account_id,
        account_name=email, scopes=tuple(scope.split()),
        refresh_token_encrypted=encrypted_refresh, status="connected",
    ), transaction)
    response = RedirectResponse("/v1/connections?connected=calendar", status_code=303)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@router.get("/connections/calendar")
def calendar_connection_status(request: Request, response: Response) -> dict[str, str]:
    session = current_session(request)
    store: ConnectionStore = request.app.state.user_connection_store
    connection = store.get_connection(session.user_id, PROVIDER)
    response.headers["Cache-Control"] = "no-store"
    if connection is None:
        return {"status": "not_connected"}
    return {"status": connection.status, "account_name": connection.account_name}
