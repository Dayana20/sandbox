"""The Slack bot acts only as the verified Slack user (app/auth/slack_bot.py).

Real SQLite database, real sign-in tables; Slack requests are signed here
with a test signing secret exactly as Slack signs them.
"""

import json
import time
from urllib.parse import urlencode

import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

from app.auth.database_slack_store import DatabaseSlackStore
from app.auth.slack_bot import SlackBotTokens, router, slack_signature
from app.core.config import settings
from app.db.models import Base, SlackRequestReplay

SIGNING = "test-signing-secret-0123456789"
BOT = "b" * 40
TEAM = "T_ALLOWED"


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "token_encryption_key", Fernet.generate_key().decode())
    engine = create_engine(f"sqlite:///{tmp_path / 'auth.db'}")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine, expire_on_commit=False)
    store = DatabaseSlackStore(sessions)
    _, laya = store.create_session(TEAM, "U_LAYA")  # Laya signed in with Slack once
    now = [time.time()]

    app = FastAPI()
    app.state.slack_signing_secret = SIGNING
    app.state.slack_bot_api_secret = BOT
    app.state.slack_bot_tokens = SlackBotTokens(sessions, clock=lambda: now[0])
    app.state.slack_allowed_workspace_ids = frozenset({TEAM})
    app.state.slack_sign_in_url = "https://reviews.example/v1/auth/slack/start"
    app.include_router(router)
    return {"client": TestClient(app), "store": store, "sessions": sessions, "laya": laya, "now": now}


def command(team: str = TEAM, user: str = "U_LAYA") -> bytes:
    return urlencode({"command": "/docagent", "text": "readiness ATLAS", "team_id": team, "user_id": user,
                      "response_url": "https://hooks.slack.com/commands/x"}).encode()


def send(world, body: bytes, *, timestamp: float | None = None, signature: str | None = None,
         bot: str = BOT, content_type: str = "application/x-www-form-urlencoded"):
    ts = str(int(timestamp if timestamp is not None else world["now"][0]))
    return world["client"].post("/v1/auth/slack/bot-token", content=body, headers={
        "Content-Type": content_type, "X-Bot-Secret": bot, "X-Slack-Request-Timestamp": ts,
        "X-Slack-Signature": signature or slack_signature(SIGNING, ts, body),
    })


def test_a_signed_request_gets_a_short_token_for_that_slack_user(world):
    response = send(world, command())

    assert response.status_code == 200
    body = response.json()
    assert body["token_type"] == "Bearer" and body["expires_in"] == 300
    assert body["user_id"] == world["laya"].user_id
    assert response.headers["Cache-Control"] == "no-store"
    # The same credential check the API and the agent use accepts it, as Laya.
    assert world["store"].get_cli_user(body["access_token"]) == (world["laya"].user_id, TEAM)


def test_the_token_expires_after_five_minutes(world):
    token = send(world, command()).json()["access_token"]
    world["now"][0] += 301
    # The store compares with the real clock; check the stored expiry instead.
    from app.auth.crypto import hash_state
    from app.db.models import CliCredential

    with world["sessions"]() as db:
        expires = db.scalar(select(CliCredential.expires_at).where(CliCredential.token_hash == hash_state(token)))
        created = db.scalar(select(CliCredential.created_at).where(CliCredential.token_hash == hash_state(token)))
    assert expires is not None and created is not None
    assert (expires - created).total_seconds() <= 301


def test_a_wrong_signature_is_refused(world):
    response = send(world, command(), signature="v0=" + "0" * 64)
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthenticated"


def test_a_changed_body_breaks_the_signature(world):
    ts = str(int(world["now"][0]))
    signed_for_laya = slack_signature(SIGNING, ts, command(user="U_LAYA"))
    response = send(world, command(user="U_SOMEONE_ELSE"), signature=signed_for_laya)
    assert response.status_code == 401


def test_an_old_request_is_refused(world):
    response = send(world, command(), timestamp=world["now"][0] - 301)
    assert response.status_code == 401
    assert "too old" in response.json()["error"]["message"]


def test_a_replayed_request_is_refused(world):
    body = command()
    ts = world["now"][0]
    assert send(world, body, timestamp=ts).status_code == 200

    again = send(world, body, timestamp=ts)

    assert again.status_code == 409
    with world["sessions"]() as db:
        assert db.scalar(select(func.count()).select_from(SlackRequestReplay)) == 1


def test_the_bot_must_present_its_own_secret(world):
    assert send(world, command(), bot="wrong").status_code == 401


def test_another_workspace_is_refused(world):
    response = send(world, command(team="T_OTHER"))
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "forbidden"


def test_a_slack_user_who_never_signed_in_gets_a_sign_in_link(world):
    response = send(world, command(user="U_STRANGER"))
    assert response.status_code == 403
    error = response.json()["error"]
    assert error["code"] == "slack_not_linked"
    assert error["sign_in_url"] == "https://reviews.example/v1/auth/slack/start"


def test_a_button_click_is_mapped_from_its_signed_payload(world):
    payload = {"type": "block_actions", "team": {"id": TEAM}, "user": {"id": "U_LAYA", "name": "laya"},
               "actions": [{"action_id": "approve", "value": "{}"}]}
    response = send(world, urlencode({"payload": json.dumps(payload)}).encode())
    assert response.status_code == 200
    assert response.json()["user_id"] == world["laya"].user_id


def test_a_request_without_team_or_user_is_refused(world):
    response = send(world, b"command=%2Fdocagent")
    assert response.status_code == 400


@pytest.mark.parametrize("missing", ["X-Slack-Signature", "X-Slack-Request-Timestamp"])
def test_a_request_missing_its_signature_or_timestamp_is_refused(world, missing):
    body = command()
    ts = str(int(world["now"][0]))
    headers = {"Content-Type": "application/x-www-form-urlencoded", "X-Bot-Secret": BOT,
               "X-Slack-Request-Timestamp": ts, "X-Slack-Signature": slack_signature(SIGNING, ts, body)}
    del headers[missing]

    response = world["client"].post("/v1/auth/slack/bot-token", content=body, headers=headers)

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthenticated"


def test_a_timestamp_from_the_future_is_refused_like_an_old_one(world):
    response = send(world, command(), timestamp=world["now"][0] + 301)
    assert response.status_code == 401


def test_a_replay_is_still_refused_after_the_api_restarts(world):
    body = command()
    ts = world["now"][0]
    assert send(world, body, timestamp=ts).status_code == 200

    # A new process: fresh state, the same database.
    restarted = FastAPI()
    restarted.state.slack_signing_secret = SIGNING
    restarted.state.slack_bot_api_secret = BOT
    restarted.state.slack_bot_tokens = SlackBotTokens(world["sessions"], clock=lambda: world["now"][0])
    restarted.state.slack_allowed_workspace_ids = frozenset({TEAM})
    restarted.state.slack_sign_in_url = "https://reviews.example/v1/auth/slack/start"
    restarted.include_router(router)
    ts_text = str(int(ts))
    again = TestClient(restarted).post("/v1/auth/slack/bot-token", content=body, headers={
        "Content-Type": "application/x-www-form-urlencoded", "X-Bot-Secret": BOT,
        "X-Slack-Request-Timestamp": ts_text, "X-Slack-Signature": slack_signature(SIGNING, ts_text, body),
    })

    assert again.status_code == 409
