"""Local-only user-scoped Trello connection using OAuth 1.0a."""

import json
import logging
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote, urlencode

import requests
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from oauthlib.oauth1.rfc5849.errors import OAuth1Error
from requests_oauthlib import OAuth1Session

from app.auth.connection_store import ConnectionStore, OAuthTransaction, ProviderConnection
from app.auth.crypto import CryptoError, TokenCipher, hash_state
from app.auth.deps import CurrentUser, get_api_user
from app.auth.provider_disconnect import RevocationFailed, disconnect
from app.auth.provider_oauth import require_csrf, save_provider_connection, session_hash
from app.auth.slack import current_session

PROVIDER = "issues"
REQUEST_TOKEN_URL = "https://trello.com/1/OAuthGetRequestToken"
AUTHORIZE_URL = "https://trello.com/1/OAuthAuthorizeToken"
ACCESS_TOKEN_URL = "https://trello.com/1/OAuthGetAccessToken"
MEMBER_URL = "https://api.trello.com/1/members/me"
SCOPES = ("read", "write")
TIMEOUT = 15


def suppress_sensitive_oauth_debug_logs() -> None:
    # The Trello revocation URL contains the token; HTTP DEBUG logs include URLs.
    for name in (
        "requests_oauthlib.oauth1_auth", "requests_oauthlib.oauth1_session",
        "urllib3.connectionpool",
    ):
        logging.getLogger(name).setLevel(logging.INFO)


def client(request: Request, **kwargs: Any) -> OAuth1Session:
    return OAuth1Session(
        client_key=request.app.state.trello_user_app_key,
        client_secret=request.app.state.trello_user_app_secret,
        **kwargs,
    )


router = APIRouter(prefix="/v1", tags=["local user Trello"])


def revoke_trello(request: Request, connection: ProviderConnection) -> None:
    try:
        credentials = json.loads(TokenCipher().decrypt(
            connection.refresh_token_encrypted, connection.user_id
        ))
        token, secret = credentials["token"], credentials["token_secret"]
        if not isinstance(token, str) or not token or not isinstance(secret, str) or not secret:
            raise ValueError("Invalid credentials.")
    except (ValueError, KeyError, TypeError):
        raise RevocationFailed() from None
    oauth = client(request, resource_owner_key=token, resource_owner_secret=secret)
    try:
        result = oauth.delete(
            f"https://api.trello.com/1/tokens/{quote(token, safe='')}/",
            timeout=TIMEOUT, allow_redirects=False,
        )
        if result.status_code != 200:
            raise RevocationFailed()
    except (OAuth1Error, requests.RequestException):
        raise RevocationFailed() from None
    finally:
        oauth.close()


@router.post("/connections/trello/disconnect")
def disconnect_trello(
    request: Request, response: Response, user: CurrentUser = Depends(get_api_user)
) -> dict[str, str]:
    return disconnect(request, response, user, PROVIDER, lambda c: revoke_trello(request, c))


@router.post("/connections/trello/start")
def start_trello_connection(request: Request, response: Response) -> dict[str, str]:
    session = current_session(request)
    require_csrf(request, session.csrf_token)
    store: ConnectionStore = request.app.state.user_connection_store
    generation = store.lifecycle_generation(session.user_id, PROVIDER)
    try:
        TokenCipher().encrypt("configuration-check", session.user_id)
    except CryptoError:
        raise HTTPException(503, "Token encryption is not configured correctly.") from None
    oauth = client(request, callback_uri=request.app.state.trello_user_redirect_uri)
    try:
        result = oauth.fetch_request_token(
            REQUEST_TOKEN_URL, timeout=TIMEOUT, allow_redirects=False
        )
    except (OAuth1Error, requests.RequestException, ValueError):
        raise HTTPException(502, "Trello authorization could not be started.") from None
    finally:
        oauth.close()
    token, secret = result.get("oauth_token"), result.get("oauth_token_secret")
    if not isinstance(token, str) or not token or not isinstance(secret, str) or not secret:
        raise HTTPException(502, "Trello did not return valid authorization details.")
    if result.get("oauth_callback_confirmed") != "true":
        raise HTTPException(502, "Trello did not confirm the authorization callback.")
    try:
        encrypted = TokenCipher().encrypt(secret, session.user_id)
    except CryptoError:
        raise HTTPException(503, "Trello transaction could not be encrypted.") from None
    if current_session(request) != session:
        raise HTTPException(401, "Sign in required.")
    store.create_transaction(OAuthTransaction(
        state_hash=hash_state(token), provider=PROVIDER, user_id=session.user_id,
        session_hash=session_hash(request), verifier_encrypted=encrypted,
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
    ), generation)
    params = urlencode({
        "oauth_token": token, "name": "Document Storage Agent",
        "scope": ",".join(SCOPES), "expiration": "1day",
    })
    response.headers["Cache-Control"] = "no-store"
    return {"authorization_url": f"{AUTHORIZE_URL}?{params}"}


@router.get("/auth/trello/callback")
def finish_trello_connection(request: Request) -> Response:
    session = current_session(request)
    token = request.query_params.get("oauth_token") or request.query_params.get("denied")
    if not token or len(token) > 1024:
        raise HTTPException(400, "Invalid or expired Trello transaction.")
    store: ConnectionStore = request.app.state.user_connection_store
    transaction = store.consume_transaction(
        hash_state(token), PROVIDER, session.user_id, session_hash(request), datetime.now(UTC)
    )
    if transaction is None:
        raise HTTPException(400, "Invalid or expired Trello transaction.")
    verifier = request.query_params.get("oauth_verifier")
    if not verifier or len(verifier) > 1024 or request.query_params.get("denied"):
        raise HTTPException(400, "Trello authorization was not completed.")
    try:
        secret = TokenCipher().decrypt(transaction.verifier_encrypted, session.user_id)
    except CryptoError:
        raise HTTPException(503, "Trello transaction could not be decrypted.") from None
    oauth = client(request, resource_owner_key=token, resource_owner_secret=secret, verifier=verifier)
    try:
        result = oauth.fetch_access_token(ACCESS_TOKEN_URL, timeout=TIMEOUT, allow_redirects=False)
    except (OAuth1Error, requests.RequestException, ValueError):
        raise HTTPException(502, "Trello authorization failed.") from None
    finally:
        oauth.close()
    access_token, access_secret = result.get("oauth_token"), result.get("oauth_token_secret")
    if (
        not isinstance(access_token, str) or not access_token
        or not isinstance(access_secret, str) or not access_secret
    ):
        raise HTTPException(502, "Trello did not return the required credentials.")
    account_client = client(
        request, resource_owner_key=access_token, resource_owner_secret=access_secret
    )
    try:
        member_response = account_client.get(
            MEMBER_URL, params={"fields": "id,fullName"}, timeout=TIMEOUT,
            allow_redirects=False,
        )
        member_response.raise_for_status()
        if member_response.status_code != 200:
            raise HTTPException(502, "Trello account verification failed.")
        member = member_response.json()
    except (requests.RequestException, ValueError):
        raise HTTPException(502, "Trello account verification failed.") from None
    finally:
        account_client.close()
    if not isinstance(member, dict):
        raise HTTPException(502, "Trello account verification failed.")
    account_id, name = member.get("id"), member.get("fullName")
    if not isinstance(account_id, str) or not account_id or not isinstance(name, str) or not name:
        raise HTTPException(502, "Trello account verification failed.")
    try:
        encrypted = TokenCipher().encrypt(
            json.dumps({
                "token": access_token, "token_secret": access_secret,
                "expires_at": (transaction.expires_at + timedelta(hours=23, minutes=55)).isoformat(),
            }),
            session.user_id,
        )
    except CryptoError:
        raise HTTPException(503, "Trello credentials could not be encrypted.") from None
    if current_session(request) != session:
        raise HTTPException(401, "Sign in required.")
    save_provider_connection(request, ProviderConnection(
        user_id=session.user_id, provider=PROVIDER, account_id=account_id,
        account_name=name, scopes=SCOPES, refresh_token_encrypted=encrypted,
        status="connected",
    ), transaction)
    response = RedirectResponse("/v1/connections?connected=trello", status_code=303)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@router.get("/connections/trello")
def trello_connection_status(request: Request, response: Response) -> dict[str, str]:
    session = current_session(request)
    store: ConnectionStore = request.app.state.user_connection_store
    connection = store.get_connection(session.user_id, PROVIDER)
    response.headers["Cache-Control"] = "no-store"
    if store.revocation_pending(session.user_id, PROVIDER):
        return {"status": "revocation_pending"}
    if connection is None:
        return {"status": "not_connected"}
    try:
        payload = json.loads(TokenCipher().decrypt(connection.refresh_token_encrypted, session.user_id))
        expires_at = datetime.fromisoformat(payload["expires_at"])
        if expires_at.tzinfo is None:
            raise ValueError("Missing timezone")
    except (CryptoError, ValueError, TypeError, KeyError):
        raise HTTPException(503, "Trello credentials could not be read.") from None
    if datetime.now(UTC) >= expires_at:
        return {"status": "reauth_required", "account_name": connection.account_name}
    return {"status": connection.status, "account_name": connection.account_name}
