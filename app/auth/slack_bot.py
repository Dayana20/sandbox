"""
    The Slack bot acts as the Slack user who triggered it, and never as anyone else.

    The bot forwards Slack's original signed request here unchanged. This
    route, not the bot, decides who the user is:

    1. The bot itself must present its own secret (X-Bot-Secret).
    2. Slack's signature (v0, HMAC-SHA256 with the signing secret) must match
       the exact body, and the timestamp must be at most 5 minutes old.
    3. Each accepted signature is recorded; the same request again is refused.
    4. The team and user come only from the signed body. The workspace must be
       allowed and the Slack user must already have signed in with Slack
       (a SlackIdentity row), so an unlinked user gets a sign-in link instead.

    It answers with a 5-minute bearer credential for that user, in the format
    the API and the agent already accept. Nothing from the body is logged.
"""

import hashlib
import hmac
import json
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.auth.crypto import hash_state
from app.db.models import CliCredential, SlackIdentity, SlackRequestReplay, User

MAX_AGE_SECONDS = 5 * 60
TOKEN_SECONDS = 5 * 60
MAX_BODY_BYTES = 64 * 1024
HEADERS = {"Cache-Control": "no-store", "Pragma": "no-cache"}

router = APIRouter(prefix="/v1/auth/slack", tags=["Slack bot"])


@dataclass(frozen=True)
class BotToken:
    access_token: str
    expires_in: int
    user_id: str


class SlackRequestError(Exception):
    def __init__(self, status: int, code: str, message: str, extra: dict[str, str] | None = None) -> None:
        super().__init__(message)
        self.status, self.code, self.message, self.extra = status, code, message, extra or {}


def slack_signature(signing_secret: str, timestamp: str, body: bytes) -> str:
    base = b"v0:" + timestamp.encode() + b":" + body
    return "v0=" + hmac.new(signing_secret.encode(), base, hashlib.sha256).hexdigest()


def verify_slack_request(
    signing_secret: str, timestamp: str | None, signature: str | None, body: bytes, now: float
) -> None:
    """Raises SlackRequestError unless Slack signed exactly this body less than 5 minutes ago."""
    # ASCII only (found by fuzzing): "²" passes isdigit() but not int(), and compare_digest refuses
    # non-ASCII text, so either used to raise a 500 before the signature was checked.
    if (
        not timestamp or not signature
        or not (timestamp.isascii() and timestamp.isdigit()) or not signature.isascii()
    ):
        raise SlackRequestError(401, "unauthenticated", "The request is not signed by Slack.")
    if abs(now - int(timestamp)) > MAX_AGE_SECONDS:
        raise SlackRequestError(401, "unauthenticated", "The Slack request is too old.")
    if not hmac.compare_digest(slack_signature(signing_secret, timestamp, body), signature):
        raise SlackRequestError(401, "unauthenticated", "The Slack signature does not match.")


def slack_ids(body: bytes, content_type: str) -> tuple[str, str]:
    """(team_id, user_id) from the signed body: a slash command, a button click or an event."""
    try:
        if content_type.startswith("application/json"):
            data: Any = json.loads(body)
            event = data.get("event") or {}
            return str(data["team_id"]), str(event["user"])
        form = {k: v[0] for k, v in parse_qs(body.decode("utf-8"), strict_parsing=False).items()}
        if "payload" in form:  # a button click (interactivity)
            payload = json.loads(form["payload"])
            return str(payload["team"]["id"]), str(payload["user"]["id"])
        return form["team_id"], form["user_id"]  # a slash command
    except (KeyError, TypeError, ValueError, UnicodeDecodeError, AttributeError):  # AttributeError: a JSON body that
        # is not an object, e.g. `null` or `[]` (found by fuzzing)
        raise SlackRequestError(400, "invalid_request", "The Slack request has no team or user.") from None


class SlackBotTokens:
    """Turns a verified Slack user into a short-lived credential for the linked account."""

    def __init__(self, sessions: sessionmaker[Session], clock: Callable[[], float] = time.time) -> None:
        self._sessions = sessions
        self._clock = clock

    def remember(self, signature: str) -> None:
        """Record an accepted signature; the same one again is a replay."""
        now = datetime.fromtimestamp(self._clock(), UTC)
        try:
            with self._sessions.begin() as db:
                db.execute(delete(SlackRequestReplay).where(SlackRequestReplay.expires_at < now))
                db.add(SlackRequestReplay(
                    signature_hash=hash_state(signature),
                    expires_at=now + timedelta(seconds=2 * MAX_AGE_SECONDS),
                ))
        except IntegrityError:
            raise SlackRequestError(409, "conflict", "This Slack request was already used.") from None

    def issue(self, team_id: str, slack_user_id: str) -> BotToken | None:
        now = datetime.fromtimestamp(self._clock(), UTC)
        token = "sfcli_" + secrets.token_urlsafe(32)
        with self._sessions.begin() as db:
            identity = db.execute(
                select(SlackIdentity.id, SlackIdentity.user_id)
                .join(User, SlackIdentity.user_id == User.id)
                .where(
                    SlackIdentity.team_id == team_id,
                    SlackIdentity.slack_user_id == slack_user_id,
                    User.disabled_at.is_(None),
                )
            ).one_or_none()
            if identity is None:
                return None
            db.add(CliCredential(
                token_hash=hash_state(token), user_id=identity.user_id,
                slack_identity_id=identity.id, expires_at=now + timedelta(seconds=TOKEN_SECONDS),
            ))
        return BotToken(token, TOKEN_SECONDS, identity.user_id)


def _error(exc: SlackRequestError) -> JSONResponse:
    return JSONResponse(
        {"error": {"code": exc.code, "message": exc.message, **exc.extra}},
        status_code=exc.status, headers=HEADERS,
    )


@router.post("/bot-token")
async def bot_token(request: Request) -> JSONResponse:
    state = request.app.state
    bot_secret = request.headers.get("X-Bot-Secret", "")
    if not hmac.compare_digest(bot_secret.encode(), state.slack_bot_api_secret.encode()):
        return _error(SlackRequestError(401, "unauthenticated", "Unknown bot."))

    body = await request.body()
    if len(body) > MAX_BODY_BYTES:
        return _error(SlackRequestError(413, "file_too_large", "The Slack request is too large."))
    tokens: SlackBotTokens = state.slack_bot_tokens
    try:
        signature = request.headers.get("X-Slack-Signature")
        verify_slack_request(
            state.slack_signing_secret, request.headers.get("X-Slack-Request-Timestamp"),
            signature, body, tokens._clock(),
        )
        team_id, slack_user_id = slack_ids(body, request.headers.get("Content-Type", ""))
        if team_id not in state.slack_allowed_workspace_ids:
            raise SlackRequestError(403, "forbidden", "This Slack workspace is not allowed.")
        assert signature is not None
        tokens.remember(signature)
        issued = tokens.issue(team_id, slack_user_id)
        if issued is None:
            raise SlackRequestError(403, "slack_not_linked", "Sign in with Slack once before using the bot.",
                                    {"sign_in_url": state.slack_sign_in_url})
    except SlackRequestError as exc:
        return _error(exc)
    return JSONResponse(
        {"access_token": issued.access_token, "token_type": "Bearer", "expires_in": issued.expires_in,
         "user_id": issued.user_id},
        headers=HEADERS,
    )
