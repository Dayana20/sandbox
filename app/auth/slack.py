"""Slack sign-in and session routes."""

import hashlib
import secrets
import threading
import time
from dataclasses import dataclass
from typing import Any

import httpx
from authlib.integrations.base_client import OAuthError
from authlib.integrations.starlette_client import OAuth
from authlib.jose.errors import JoseError
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse, Response
from starlette.concurrency import run_in_threadpool

from app.auth.errors import Unauthenticated

SESSION_COOKIE = "local_slack_session"
SESSION_SECONDS = 8 * 60 * 60
TRANSACTION_SECONDS = 5 * 60
TEAM_CLAIM = "https://slack.com/team_id"
USER_CLAIM = "https://slack.com/user_id"


@dataclass(frozen=True)
class SlackSession:
    user_id: str
    team_id: str
    slack_user_id: str
    csrf_token: str
    expires_at: float


class LocalSlackStore:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._transactions: dict[str, float] = {}
        self._sessions: dict[str, SlackSession] = {}

    @staticmethod
    def _hash(value: str) -> str:
        return hashlib.sha256(value.encode("utf-8")).hexdigest()

    def _prune(self, now: float) -> None:
        self._transactions = {k: v for k, v in self._transactions.items() if v > now}
        self._sessions = {k: v for k, v in self._sessions.items() if v.expires_at > now}

    def start_transaction(self) -> str:
        state = secrets.token_urlsafe(32)
        now = time.monotonic()
        with self._lock:
            self._prune(now)
            self._transactions[self._hash(state)] = now + TRANSACTION_SECONDS
        return state

    def consume_transaction(self, state: str) -> bool:
        now = time.monotonic()
        with self._lock:
            self._prune(now)
            return self._transactions.pop(self._hash(state), None) is not None

    def create_session(self, team_id: str, user_id: str) -> tuple[str, SlackSession]:
        token = secrets.token_urlsafe(32)
        now = time.monotonic()
        session = SlackSession(
            user_id=f"slack:{team_id}:{user_id}",
            team_id=team_id,
            slack_user_id=user_id,
            csrf_token=secrets.token_urlsafe(32),
            expires_at=now + SESSION_SECONDS,
        )
        with self._lock:
            self._prune(now)
            self._sessions[self._hash(token)] = session
        return token, session

    def get_session(self, token: str | None) -> SlackSession | None:
        if not token:
            return None
        now = time.monotonic()
        with self._lock:
            self._prune(now)
            return self._sessions.get(self._hash(token))

    def revoke_session(self, token: str | None) -> None:
        if token:
            with self._lock:
                self._sessions.pop(self._hash(token), None)


def create_slack_oauth(client_id: str, client_secret: str) -> Any:
    oauth = OAuth()
    return oauth.register(
        name="slack",
        client_id=client_id,
        client_secret=client_secret,
        server_metadata_url="https://slack.com/.well-known/openid-configuration",
        client_kwargs={"scope": "openid profile", "timeout": 10},
    )


def current_session(request: Request) -> SlackSession:
    store: LocalSlackStore = request.app.state.local_slack_store
    session = store.get_session(request.cookies.get(SESSION_COOKIE))
    if session is None or session.team_id not in request.app.state.slack_allowed_workspace_ids:
        raise Unauthenticated()
    return session


router = APIRouter(prefix="/v1", tags=["Slack sign-in"])


@router.get("/auth/slack/start")
async def start_slack_sign_in(request: Request) -> Response:
    store: LocalSlackStore = request.app.state.local_slack_store
    state = await run_in_threadpool(store.start_transaction)
    try:
        response: Response = await request.app.state.slack_oauth.authorize_redirect(
            request, request.app.state.slack_redirect_uri, state=state
        )
    except (httpx.HTTPError, OAuthError):
        raise HTTPException(503, "Slack sign-in is unavailable.") from None
    response.headers["Cache-Control"] = "no-store"
    return response


@router.get("/auth/slack/callback")
async def finish_slack_sign_in(request: Request) -> Response:
    state = request.query_params.get("state")
    store: LocalSlackStore = request.app.state.local_slack_store
    if not state or not await run_in_threadpool(store.consume_transaction, state):
        raise HTTPException(400, "Invalid or expired sign-in transaction.")
    try:
        token = await request.app.state.slack_oauth.authorize_access_token(request, leeway=0)
    except (OAuthError, JoseError, httpx.HTTPError, ValueError):
        raise HTTPException(400, "Slack sign-in could not be verified.") from None
    userinfo = token.get("userinfo")
    if not isinstance(userinfo, dict):
        raise HTTPException(400, "Slack sign-in could not be verified.")
    team_id, user_id, subject = userinfo.get(TEAM_CLAIM), userinfo.get(USER_CLAIM), userinfo.get("sub")
    if (
        not isinstance(team_id, str) or not team_id
        or not isinstance(user_id, str) or not user_id
        or not isinstance(subject, str) or not subject
    ):
        raise HTTPException(400, "Slack sign-in could not be verified.")
    if subject != user_id:
        raise HTTPException(400, "Slack sign-in could not be verified.")
    if team_id not in request.app.state.slack_allowed_workspace_ids:
        raise HTTPException(403, "Slack workspace is not allowed.")
    await run_in_threadpool(store.revoke_session, request.cookies.get(SESSION_COOKIE))
    session_token, _ = await run_in_threadpool(store.create_session, team_id, user_id)
    # A CLI sign-in goes on to its consent page. Otherwise the Connect page, where a new user's
    # next step is, when it is mounted; /v1/me (the session as JSON) when it is not.
    if "cli_authorization" in request.session and getattr(request.app.state, "cli_oauth_store", None) is not None:
        destination = "/v1/auth/cli/consent"
    elif getattr(request.app.state, "connections_page", False):
        destination = "/v1/connections"
    else:
        destination = "/v1/me"
    response = RedirectResponse(destination, status_code=303)
    response.set_cookie(
        SESSION_COOKIE, session_token, max_age=SESSION_SECONDS, httponly=True,
        samesite="lax", secure=request.app.state.slack_secure_cookie, path="/",
    )
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@router.get("/me")
def get_me(request: Request, response: Response) -> dict[str, str]:
    session = current_session(request)
    response.headers["Cache-Control"] = "no-store"
    return {
        "id": session.user_id,
        "slack_team_id": session.team_id,
        "slack_user_id": session.slack_user_id,
        "csrf_token": session.csrf_token,
    }


@router.post("/auth/logout", status_code=204)
def logout(request: Request) -> Response:
    session = current_session(request)
    csrf = request.headers.get("X-CSRF-Token", "")
    if not secrets.compare_digest(csrf.encode("utf-8"), session.csrf_token.encode("utf-8")):
        raise HTTPException(403, "Invalid CSRF token.")
    store: LocalSlackStore = request.app.state.local_slack_store
    store.revoke_session(request.cookies.get(SESSION_COOKIE))
    response = Response(status_code=204)
    response.delete_cookie(
        SESSION_COOKIE, path="/", httponly=True, samesite="lax",
        secure=request.app.state.slack_secure_cookie,
    )
    response.headers["Cache-Control"] = "no-store"
    return response
