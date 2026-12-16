import os
import uuid
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

import pytest
import requests
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text, update
from sqlalchemy.orm import sessionmaker
from starlette.responses import RedirectResponse

from app.auth.connection_store import ProviderConnection
from app.auth.cli_oauth_store import CliOAuthStore
from app.auth.crypto import hash_state
from app.auth.database_connection_store import DatabaseConnectionStore
from app.auth.database_slack_store import DatabaseSlackStore
from app.auth.errors import Unauthenticated
from app.auth.slack import SESSION_COOKIE, TEAM_CLAIM, USER_CLAIM
from app.core.config import settings
from app.db.models import (
    AuthSession, Base, CliAuthorizationCode, CliRefreshToken, CliTokenFamily, User,
)
from app.main import create_app
from app.integrations import google_calendar_oauth, trello_oauth
from app.providers.dropbox import user_oauth
from app.providers.dropbox.local_oauth import SCOPES


@pytest.fixture
def database(tmp_path, monkeypatch):
    url = os.getenv("AUTH_TEST_DATABASE_URL") or f"sqlite:///{tmp_path / 'auth.db'}"
    if os.getenv("AUTH_TEST_DATABASE_URL"):
        schema = "auth_test_" + uuid.uuid4().hex
        admin = create_engine(url)
        with admin.begin() as connection:
            connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        engine = create_engine(url, connect_args={"options": f"-csearch_path={schema}"})
    else:
        schema = None
        engine = create_engine(url)
    Base.metadata.create_all(engine)
    monkeypatch.setattr(settings, "token_encryption_key", Fernet.generate_key().decode())
    yield sessionmaker(engine, expire_on_commit=False)
    engine.dispose()
    if schema is not None:
        with admin.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin.dispose()


def test_sessions_and_state_survive_store_recreation(database):
    first = DatabaseSlackStore(database)
    state = first.start_transaction()
    token, alice = first.create_session("team", "alice")
    other_token, other = first.create_session("other-team", "alice")
    _, same = first.create_session("team", "alice")
    assert alice.user_id == same.user_id
    assert alice.user_id != other.user_id
    second = DatabaseSlackStore(database)
    assert second.consume_transaction(state)
    assert not first.consume_transaction(state)
    assert second.get_session(token) == alice
    assert second.get_session(other_token) == other
    with database() as db:
        row = db.get(AuthSession, hash_state(token))
        assert row.token_hash != token
        assert alice.csrf_token not in row.csrf_token_encrypted
    first.revoke_session(token)
    assert second.get_session(token) is None
    assert second.get_session(other_token) is not None


def test_session_expiry_and_disabled_user(database):
    store = DatabaseSlackStore(database)
    token, session = store.create_session("team", "alice")
    with database.begin() as db:
        db.execute(update(AuthSession).where(
            AuthSession.token_hash == hash_state(token)
        ).values(expires_at=datetime.now(UTC) - timedelta(seconds=1)))
    assert store.get_session(token) is None
    active_token, _ = store.create_session("team", "alice")
    with database.begin() as db:
        db.execute(update(User).where(User.id == session.user_id).values(disabled_at=datetime.now(UTC)))
    assert store.get_session(active_token) is None
    with pytest.raises(Unauthenticated):
        store.create_session("team", "alice")


def test_revoked_session_cannot_save_connection(database):
    slack = DatabaseSlackStore(database)
    token, session = slack.create_session("team", "alice")
    connection = ProviderConnection(
        user_id=session.user_id, provider="storage", account_id="account",
        account_name="Account", scopes=("read",), refresh_token_encrypted="encrypted",
        status="connected",
    )
    store = DatabaseConnectionStore(database)
    slack.revoke_session(token)
    with pytest.raises(Unauthenticated):
        store.save_connection_for_session(connection, hash_state(token))
    assert store.get_connection(session.user_id, "storage") is None


def test_inflight_revocation_prevents_later_save(database):
    slack = DatabaseSlackStore(database)
    token, session = slack.create_session("team", "alice")
    connection = ProviderConnection(
        user_id=session.user_id, provider="storage", account_id="account",
        account_name="Account", scopes=("read",), refresh_token_encrypted="encrypted",
        status="connected",
    )
    store = DatabaseConnectionStore(database)
    with ThreadPoolExecutor(max_workers=1) as pool:
        with database.begin() as db:
            db.execute(update(AuthSession).where(
                AuthSession.token_hash == hash_state(token)
            ).values(revoked_at=datetime.now(UTC)))
            future = pool.submit(store.save_connection_for_session, connection, hash_state(token))
        with pytest.raises(Unauthenticated):
            future.result(timeout=10)
    assert store.get_connection(session.user_id, "storage") is None


def test_one_time_state_is_atomic(database):
    store = DatabaseSlackStore(database)
    state = store.start_transaction()
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(store.consume_transaction, (state, state)))
    assert sorted(results) == [False, True]


def test_cli_code_refresh_replay_and_lost_device(database):
    slack = DatabaseSlackStore(database)
    oauth = CliOAuthStore(database)
    cookie, alice = slack.create_session("team", "alice")
    other_cookie, bob = slack.create_session("team", "bob")
    challenge = "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"
    verifier = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
    redirect = "http://127.0.0.1:12345/callback"
    teams = frozenset({"team"})

    code = oauth.issue_code(cookie, alice.user_id, redirect, challenge)
    assert oauth.exchange_code(code, redirect, "a" * 43, teams) is None
    assert oauth.exchange_code(code, "http://127.0.0.1:12346/callback", verifier, teams) is None
    assert oauth.exchange_code(code, redirect, verifier, frozenset({"other"})) is None
    tokens = oauth.exchange_code(code, redirect, verifier, teams)
    assert tokens is not None
    with database() as db:
        refresh = db.get(CliRefreshToken, hash_state(tokens.refresh_token))
        assert refresh is not None and refresh.token_hash != tokens.refresh_token
    assert oauth.exchange_code(code, redirect, verifier, teams) is None
    assert slack.get_cli_user(tokens.access_token) == (alice.user_id, "team")
    assert slack.get_cli_user(tokens.refresh_token) is None
    rotated = oauth.refresh(tokens.refresh_token, teams)
    assert rotated is not None and rotated.refresh_token != tokens.refresh_token
    assert oauth.refresh(tokens.refresh_token, teams) is None
    assert oauth.refresh(rotated.refresh_token, teams) is None
    assert slack.get_cli_user(tokens.access_token) is None
    assert slack.get_cli_user(rotated.access_token) is None

    pending = oauth.issue_code(cookie, alice.user_id, redirect, challenge)
    other_code = oauth.issue_code(other_cookie, bob.user_id, redirect, challenge)
    other_tokens = oauth.exchange_code(other_code, redirect, verifier, teams)
    code = oauth.issue_code(cookie, alice.user_id, redirect, challenge)
    tokens = oauth.exchange_code(code, redirect, verifier, teams)
    assert tokens is not None and other_tokens is not None
    slack.revoke_other_credentials(cookie, alice.user_id, None)
    assert oauth.exchange_code(pending, redirect, verifier, teams) is None
    assert oauth.refresh(tokens.refresh_token, teams) is None
    assert slack.get_cli_user(tokens.access_token) is None
    assert oauth.refresh(other_tokens.refresh_token, teams) is not None


def test_cli_exchange_racing_lost_device_cannot_leave_live_tokens(database):
    slack = DatabaseSlackStore(database)
    oauth = CliOAuthStore(database)
    cookie, alice = slack.create_session("team", "alice")
    challenge = "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"
    verifier = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
    redirect = "http://127.0.0.1:12345/callback"
    teams = frozenset({"team"})
    code = oauth.issue_code(cookie, alice.user_id, redirect, challenge)
    with ThreadPoolExecutor(max_workers=2) as pool:
        exchange = pool.submit(oauth.exchange_code, code, redirect, verifier, teams)
        revocation = pool.submit(slack.revoke_other_credentials, cookie, alice.user_id, None)
        tokens = exchange.result(timeout=10)
        revocation.result(timeout=10)
    if tokens is not None:
        assert slack.get_cli_user(tokens.access_token) is None
        assert oauth.refresh(tokens.refresh_token, teams) is None
    assert oauth.exchange_code(code, redirect, verifier, teams) is None


@pytest.mark.parametrize("revoke", ["lost_device", "access_logout", "refresh_logout"])
def test_cli_refresh_racing_revocation_leaves_no_live_family(database, revoke):
    slack = DatabaseSlackStore(database)
    oauth = CliOAuthStore(database)
    cookie, alice = slack.create_session("team", "alice")
    challenge = "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"
    verifier = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
    redirect = "http://127.0.0.1:12345/callback"
    teams = frozenset({"team"})
    code = oauth.issue_code(cookie, alice.user_id, redirect, challenge)
    tokens = oauth.exchange_code(code, redirect, verifier, teams)
    assert tokens is not None

    def revoke_family():
        if revoke == "lost_device":
            slack.revoke_other_credentials(cookie, alice.user_id, None)
        elif revoke == "access_logout":
            slack.revoke_cli_credential(tokens.access_token)
        else:
            oauth.revoke_refresh(tokens.refresh_token)

    with ThreadPoolExecutor(max_workers=2) as pool:
        refresh = pool.submit(oauth.refresh, tokens.refresh_token, teams)
        revocation = pool.submit(revoke_family)
        rotated = refresh.result(timeout=10)
        revocation.result(timeout=10)
    assert slack.get_cli_user(tokens.access_token) is None
    assert oauth.refresh(tokens.refresh_token, teams) is None
    if rotated is not None:
        assert slack.get_cli_user(rotated.access_token) is None
        assert oauth.refresh(rotated.refresh_token, teams) is None


def test_cli_concurrent_code_exchange_and_refresh_replay(database):
    slack = DatabaseSlackStore(database)
    oauth = CliOAuthStore(database)
    cookie, alice = slack.create_session("team", "alice")
    challenge = "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"
    verifier = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
    redirect = "http://127.0.0.1:12345/callback"
    teams = frozenset({"team"})
    code = oauth.issue_code(cookie, alice.user_id, redirect, challenge)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: oauth.exchange_code(code, redirect, verifier, teams), range(2)))
    tokens = [result for result in results if result is not None]
    assert len(tokens) == 1
    with ThreadPoolExecutor(max_workers=2) as pool:
        rotations = list(pool.map(lambda _: oauth.refresh(tokens[0].refresh_token, teams), range(2)))
    successful = [result for result in rotations if result is not None]
    assert len(successful) == 1
    assert oauth.refresh(successful[0].refresh_token, teams) is None
    assert slack.get_cli_user(successful[0].access_token) is None


def test_cli_code_and_family_expiry_and_logout(database):
    slack = DatabaseSlackStore(database)
    oauth = CliOAuthStore(database)
    cookie, alice = slack.create_session("team", "alice")
    challenge = "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"
    verifier = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
    redirect = "http://127.0.0.1:12345/callback"
    teams = frozenset({"team"})
    expired = oauth.issue_code(cookie, alice.user_id, redirect, challenge)
    with database.begin() as db:
        row = db.get(CliAuthorizationCode, hash_state(expired))
        assert row is not None and row.code_hash != expired
        row.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    assert oauth.exchange_code(expired, redirect, verifier, teams) is None
    code = oauth.issue_code(cookie, alice.user_id, redirect, challenge)
    tokens = oauth.exchange_code(code, redirect, verifier, teams)
    assert tokens is not None
    oauth.revoke_refresh(tokens.refresh_token)
    assert oauth.refresh(tokens.refresh_token, teams) is None
    assert slack.get_cli_user(tokens.access_token) is None

    code = oauth.issue_code(cookie, alice.user_id, redirect, challenge)
    tokens = oauth.exchange_code(code, redirect, verifier, teams)
    assert tokens is not None
    with database.begin() as db:
        db.execute(update(CliTokenFamily).where(
            CliTokenFamily.user_id == alice.user_id,
            CliTokenFamily.revoked_at.is_(None),
        ).values(expires_at=datetime.now(UTC) - timedelta(seconds=1)))
    assert oauth.refresh(tokens.refresh_token, teams) is None


def test_cli_access_logout_revokes_family_and_expiry_is_bounded(database):
    slack = DatabaseSlackStore(database)
    oauth = CliOAuthStore(database)
    cookie, alice = slack.create_session("team", "alice")
    challenge = "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"
    verifier = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
    redirect = "http://127.0.0.1:12345/callback"
    teams = frozenset({"team"})
    code = oauth.issue_code(cookie, alice.user_id, redirect, challenge)
    tokens = oauth.exchange_code(code, redirect, verifier, teams)
    assert tokens is not None
    with database.begin() as db:
        db.execute(update(CliTokenFamily).where(
            CliTokenFamily.user_id == alice.user_id
        ).values(expires_at=datetime.now(UTC) + timedelta(seconds=30)))
    rotated = oauth.refresh(tokens.refresh_token, teams)
    assert rotated is not None and 0 < rotated.expires_in <= 30
    slack.revoke_cli_credential(tokens.access_token)
    assert slack.get_cli_user(rotated.access_token) is None
    assert oauth.refresh(rotated.refresh_token, teams) is None
    assert slack.get_cli_user(tokens.access_token) is None


def test_concurrent_sign_in_uses_one_internal_user(database):
    store = DatabaseSlackStore(database)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: store.create_session("team", "same-user"), range(2)))
    assert results[0][1].user_id == results[1][1].user_id


def test_db_backed_dropbox_flow_survives_app_recreation(database, monkeypatch):
    for key, value in {
        "env": "development", "local_slack_sign_in": True, "local_auth_database": True,
        "local_dropbox_oauth": False, "local_user_dropbox_oauth": True,
        "local_user_calendar_oauth": False, "local_user_trello_oauth": False,
        "slack_client_id": "client", "slack_client_secret": "secret",
        "slack_session_secret": "s" * 40,
        "slack_redirect_uri": "https://localhost:8000/v1/auth/slack/callback",
        "dropbox_user_redirect_uri": "https://localhost:8000/v1/auth/dropbox/callback",
        "dropbox_app_key": "test-key",
    }.items():
        monkeypatch.setattr(settings, key, value)
    monkeypatch.setattr("app.db.session.get_sessionmaker", lambda: database)
    monkeypatch.setattr(user_oauth.OAuth2Session, "fetch_token", Mock(return_value={
        "refresh_token": "private-token", "account_id": "account", "scope": " ".join(SCOPES),
    }))
    dbx = Mock()
    dbx.users_get_current_account.return_value = SimpleNamespace(
        account_id="account", name=SimpleNamespace(display_name="Dropbox User")
    )
    monkeypatch.setattr(user_oauth.dropbox, "Dropbox", Mock(return_value=dbx))
    app = create_app()
    with TestClient(app, base_url="https://localhost:8000", client=("127.0.0.1", 1)) as c:
        token, alice = app.state.local_slack_store.create_session("team", "alice")
        c.cookies.set(SESSION_COOKIE, token)
        response = c.post(
            "/v1/connections/dropbox/start", headers={"X-CSRF-Token": alice.csrf_token}
        )
        assert response.status_code == 200
        state = parse_qs(urlsplit(response.json()["authorization_url"]).query)["state"][0]
        result = c.get("/v1/auth/dropbox/callback", params={"state": state, "code": "code"})
        assert result.status_code == 200
        assert result.url.path == "/v1/connections" and result.url.params["connected"] == "dropbox"
        assert c.get("/v1/connections/dropbox").json()["status"] == "connected"
    app2 = create_app()
    with TestClient(app2, base_url="https://localhost:8000", client=("127.0.0.1", 1)) as c:
        c.cookies.set(SESSION_COOKIE, token)
        assert c.get("/v1/me").json()["id"] == alice.user_id
        assert c.get("/v1/connections/dropbox").json()["status"] == "connected"
        assert c.get("/v1/auth/dropbox/callback", params={"state": state, "code": "code"}).status_code == 400
        bob_token, _ = app2.state.local_slack_store.create_session("team", "bob")
        c.cookies.set(SESSION_COOKIE, bob_token)
        assert c.get("/v1/connections/dropbox").json()["status"] == "not_connected"
    with database() as db:
        assert len(db.scalars(select(AuthSession)).all()) == 2


def test_slack_login_callback_persists_session(database, monkeypatch):
    for key, value in {
        "env": "development", "local_slack_sign_in": True, "local_auth_database": True,
        "local_dropbox_oauth": False, "local_user_dropbox_oauth": False,
        "local_user_calendar_oauth": False, "local_user_trello_oauth": False,
        "slack_client_id": "client", "slack_client_secret": "secret",
        "slack_session_secret": "s" * 40,
        "slack_redirect_uri": "https://localhost:8000/v1/auth/slack/callback",
    }.items():
        monkeypatch.setattr(settings, key, value)
    monkeypatch.setattr("app.db.session.get_sessionmaker", lambda: database)
    app = create_app()

    async def authorize(request, redirect_uri, state):
        return RedirectResponse(f"https://slack.com/?state={state}")

    async def exchange(request, leeway):
        return {"userinfo": {TEAM_CLAIM: "team", USER_CLAIM: "alice", "sub": "alice"}}

    monkeypatch.setattr(app.state.slack_oauth, "authorize_redirect", authorize)
    monkeypatch.setattr(app.state.slack_oauth, "authorize_access_token", exchange)
    with TestClient(app, base_url="https://localhost:8000", client=("127.0.0.1", 1)) as c:
        start = c.get("/v1/auth/slack/start", follow_redirects=False)
        state = parse_qs(urlsplit(start.headers["location"]).query)["state"][0]
        result = c.get(
            "/v1/auth/slack/callback", params={"state": state, "code": "code"},
            follow_redirects=False,
        )
        assert result.status_code == 303
        token = c.cookies.get(SESSION_COOKIE)
        identity = c.get("/v1/me").json()["id"]
        assert c.get("/v1/auth/slack/callback", params={"state": state, "code": "code"}).status_code == 400
    app = create_app()
    with TestClient(app, base_url="https://localhost:8000", client=("127.0.0.1", 1)) as c:
        c.cookies.set(SESSION_COOKIE, token)
        assert c.get("/v1/me").json()["id"] == identity


@pytest.mark.parametrize("provider", ["calendar", "trello"])
def test_other_providers_use_database_store(database, monkeypatch, provider):
    for key, value in {
        "env": "development", "local_slack_sign_in": True, "local_auth_database": True,
        "local_dropbox_oauth": False, "local_user_dropbox_oauth": False,
        "local_user_calendar_oauth": True, "local_user_trello_oauth": True,
        "slack_client_id": "client", "slack_client_secret": "secret",
        "slack_session_secret": "s" * 40,
        "slack_redirect_uri": "https://localhost:8000/v1/auth/slack/callback",
        "google_client_id": "google-client", "google_client_secret": "google-secret",
        "google_calendar_redirect_uri": "https://localhost:8000/v1/auth/calendar/callback",
        "trello_api_key": "trello-key", "trello_app_secret": "trello-secret",
        "trello_user_redirect_uri": "https://localhost:8000/v1/auth/trello/callback",
    }.items():
        monkeypatch.setattr(settings, key, value)
    monkeypatch.setattr("app.db.session.get_sessionmaker", lambda: database)
    claims = {"sub": "google-id", "email": "alice@example.com", "email_verified": True}
    monkeypatch.setattr(google_calendar_oauth.OAuth2Session, "fetch_token", lambda *args, **kwargs: {
        "refresh_token": "private", "id_token": "id-token",
        "scope": google_calendar_oauth.CALENDAR_SCOPE,
    })
    monkeypatch.setattr(
        google_calendar_oauth.id_token, "verify_oauth2_token", lambda *args: claims
    )
    monkeypatch.setattr(trello_oauth.OAuth1Session, "fetch_request_token", lambda *args, **kwargs: {
        "oauth_token": "temporary", "oauth_token_secret": "temporary-secret",
        "oauth_callback_confirmed": "true",
    })
    monkeypatch.setattr(trello_oauth.OAuth1Session, "fetch_access_token", lambda *args, **kwargs: {
        "oauth_token": "access", "oauth_token_secret": "secret",
    })

    def member(*args, **kwargs):
        response = requests.Response()
        response.status_code = 200
        response._content = json.dumps({"id": "member", "fullName": "Alice"}).encode()
        return response

    monkeypatch.setattr(trello_oauth.OAuth1Session, "get", member)
    app = create_app()
    with TestClient(app, base_url="https://localhost:8000", client=("127.0.0.1", 1)) as c:
        token, alice = app.state.local_slack_store.create_session("team", "alice")
        c.cookies.set(SESSION_COOKIE, token)
        result = c.post(
            f"/v1/connections/{provider}/start", headers={"X-CSRF-Token": alice.csrf_token}
        )
        assert result.status_code == 200
        query = parse_qs(urlsplit(result.json()["authorization_url"]).query)
        if provider == "calendar":
            claims["nonce"] = query["nonce"][0]
            callback = {"state": query["state"][0], "code": "code"}
        else:
            callback = {"oauth_token": query["oauth_token"][0], "oauth_verifier": "verifier"}
        result = c.get(f"/v1/auth/{provider}/callback", params=callback)
        assert result.status_code == 200
        assert result.url.path == "/v1/connections" and result.url.params["connected"] == provider
        assert c.get(f"/v1/connections/{provider}").json()["status"] == "connected"
    app = create_app()
    with TestClient(app, base_url="https://localhost:8000", client=("127.0.0.1", 1)) as c:
        c.cookies.set(SESSION_COOKIE, token)
        assert c.get(f"/v1/connections/{provider}").json()["status"] == "connected"
