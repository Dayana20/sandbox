from datetime import UTC, datetime, timedelta
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

import pytest
import requests
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app.auth.connection_store import OAuthTransaction
from app.auth.crypto import TokenCipher, hash_state
from app.auth.slack import SESSION_COOKIE
from app.core.config import settings
from app.main import create_app
from app.providers.dropbox import user_oauth
from app.providers.dropbox.local_oauth import SCOPES


@pytest.fixture
def app(monkeypatch):
    for key, value in {
        "env": "development", "local_slack_sign_in": True, "local_dropbox_oauth": False,
        "local_user_dropbox_oauth": True, "slack_client_id": "client",
        "slack_client_secret": "secret", "slack_session_secret": "s" * 40,
        "slack_redirect_uri": "https://localhost:8000/v1/auth/slack/callback",
        "dropbox_user_redirect_uri": "https://localhost:8000/v1/auth/dropbox/callback",
        "dropbox_app_key": "test-key", "token_encryption_key": Fernet.generate_key().decode(),
    }.items():
        monkeypatch.setattr(settings, key, value)
    return create_app()


@pytest.fixture
def client(app, monkeypatch):
    fetch = Mock(return_value={
        "refresh_token": "private-token", "account_id": "dbid:account", "scope": " ".join(SCOPES),
    })
    monkeypatch.setattr(user_oauth.OAuth2Session, "fetch_token", fetch)
    dbx = Mock()
    dbx.users_get_current_account.return_value = SimpleNamespace(
        account_id="dbid:account", name=SimpleNamespace(display_name="Dropbox User")
    )
    monkeypatch.setattr(user_oauth.dropbox, "Dropbox", Mock(return_value=dbx))
    with TestClient(app, base_url="https://localhost:8000", client=("127.0.0.1", 1)) as c:
        yield c, fetch, dbx


def sign_in(client, user="alice"):
    token, session = client.app.state.local_slack_store.create_session("team", user)
    client.cookies.set(SESSION_COOKIE, token)
    return session


def start(client, session):
    return client.post("/v1/connections/dropbox/start", headers={"X-CSRF-Token": session.csrf_token})


def state_from(response):
    params = parse_qs(urlsplit(response.json()["authorization_url"]).query)
    assert params["code_challenge_method"] == ["S256"]
    assert params["token_access_type"] == ["offline"]
    assert params["redirect_uri"] == ["https://localhost:8000/v1/auth/dropbox/callback"]
    return params["state"][0]


def callback(client, state):
    return client.get(
        "/v1/auth/dropbox/callback", params={"state": state, "code": "authorization-code"},
        headers={"sec-fetch-site": "cross-site", "sec-fetch-mode": "navigate",
                 "sec-fetch-dest": "document"},
        follow_redirects=True,
    )


def test_authenticated_connect_and_status(client):
    c, fetch, dbx = client
    assert c.get("/v1/connections/dropbox").status_code == 401
    session = sign_in(c)
    assert c.get("/v1/connections/dropbox").json() == {"status": "not_connected"}
    assert c.post("/v1/connections/dropbox/start").status_code == 403
    state = state_from(start(c, session))
    response = callback(c, state)
    assert response.status_code == 200
    assert response.url.path == "/v1/connections" and response.url.params["connected"] == "dropbox"
    assert c.get("/v1/connections/dropbox").json() == {"status": "connected", "account_name": "Dropbox User"}
    assert "private-token" not in response.text
    fetch.assert_called_once()
    assert fetch.call_args.kwargs["code_verifier"]
    dbx.close.assert_called_once()
    stored = c.app.state.user_connection_store.get_connection(session.user_id, "storage")
    assert stored.refresh_token_encrypted != "private-token"
    assert "private-token" not in repr(stored)
    assert TokenCipher().decrypt(stored.refresh_token_encrypted, session.user_id) == "private-token"
    assert callback(c, state).status_code == 400
    assert fetch.call_count == 1


def test_other_user_and_other_session_cannot_consume(client):
    c, fetch, _ = client
    alice = sign_in(c)
    state = state_from(start(c, alice))
    sign_in(c, "bob")
    assert callback(c, state).status_code == 400
    sign_in(c, "alice")
    assert callback(c, state).status_code == 400
    assert c.get("/v1/connections/dropbox").json() == {"status": "not_connected"}
    fetch.assert_not_called()


def test_connected_status_is_isolated_between_users(client):
    c, _, _ = client
    alice = sign_in(c)
    assert callback(c, state_from(start(c, alice))).status_code == 200
    sign_in(c, "bob")
    assert c.get("/v1/connections/dropbox").json() == {"status": "not_connected"}


def test_logout_during_exchange_prevents_saving(client, monkeypatch):
    c, _, dbx = client
    alice = sign_in(c)
    state = state_from(start(c, alice))
    token = c.cookies.get(SESSION_COOKIE)
    dbx.users_get_current_account.side_effect = lambda: (
        c.app.state.local_slack_store.revoke_session(token)
        or SimpleNamespace(account_id="dbid:account", name=SimpleNamespace(display_name="User"))
    )
    assert callback(c, state).status_code == 401
    assert c.app.state.user_connection_store.get_connection(alice.user_id, "storage") is None


def test_invalidated_transaction_during_exchange_cannot_save_connection(client):
    c, _, dbx = client
    alice = sign_in(c)
    state = state_from(start(c, alice))

    def invalidate_during_exchange():
        c.app.state.user_connection_store.invalidate_transactions(alice.user_id, "storage")
        return SimpleNamespace(
            account_id="dbid:account", name=SimpleNamespace(display_name="User")
        )

    dbx.users_get_current_account.side_effect = invalidate_during_exchange
    assert callback(c, state).status_code == 400
    assert c.app.state.user_connection_store.get_connection(alice.user_id, "storage") is None


def test_disconnect_blocks_and_retries_provider_failure(client):
    c, _, dbx = client
    assert c.post("/v1/connections/dropbox/disconnect").status_code == 401
    alice = sign_in(c)
    assert callback(c, state_from(start(c, alice))).status_code == 200
    pending_state = state_from(start(c, alice))
    assert c.post("/v1/connections/dropbox/disconnect").status_code == 403
    dbx.auth_token_revoke.side_effect = requests.Timeout("private-token")
    response = c.post(
        "/v1/connections/dropbox/disconnect", headers={"X-CSRF-Token": alice.csrf_token}
    )
    assert response.status_code == 502 and "private-token" not in response.text
    assert c.get("/v1/connections/dropbox").json() == {"status": "revocation_pending"}
    assert callback(c, pending_state).status_code == 400
    assert start(c, alice).status_code == 409
    dbx.auth_token_revoke.side_effect = None
    response = c.post(
        "/v1/connections/dropbox/disconnect", headers={"X-CSRF-Token": alice.csrf_token}
    )
    assert response.json() == {"status": "disconnected", "provider_revocation": "confirmed"}
    assert c.get("/v1/connections/dropbox").json() == {"status": "not_connected"}
    assert c.app.state.user_connection_store._connections[(alice.user_id, "storage")].refresh_token_encrypted == ""
    assert callback(c, state_from(start(c, alice))).status_code == 200


def test_invalid_state_missing_scopes_and_no_key(client, monkeypatch):
    c, fetch, _ = client
    alice = sign_in(c)
    assert callback(c, "wrong").status_code == 400
    monkeypatch.setattr(settings, "token_encryption_key", None)
    assert start(c, alice).status_code == 503
    monkeypatch.setattr(settings, "token_encryption_key", Fernet.generate_key().decode())
    state = state_from(start(c, alice))
    fetch.return_value["scope"] = "account_info.read"
    assert callback(c, state).status_code == 403
    assert c.get("/v1/connections/dropbox").json() == {"status": "not_connected"}


def test_expired_transaction_is_not_consumed(app):
    store = app.state.user_connection_store
    now = datetime.now(UTC)
    record = OAuthTransaction(
        state_hash=hash_state("state"), provider="storage", user_id="alice", session_hash=hash_state("session"),
        verifier_encrypted="ciphertext", expires_at=now - timedelta(seconds=1),
    )
    store.create_transaction(record)
    assert store.consume_transaction(record.state_hash, record.provider, record.user_id, record.session_hash, now) is None


def test_transaction_consumption_is_atomic(app):
    store = app.state.user_connection_store
    now = datetime.now(UTC)
    record = OAuthTransaction(
        state_hash=hash_state("state"), provider="storage", user_id="alice", session_hash=hash_state("session"),
        verifier_encrypted="ciphertext", expires_at=now + timedelta(minutes=5),
    )
    store.create_transaction(record)
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(
            lambda _: store.consume_transaction(
                record.state_hash, record.provider, record.user_id, record.session_hash, now
            ), range(8)
        ))
    assert results.count(record) == 1
    assert results.count(None) == 7


def test_rejects_production_configuration(monkeypatch, app):
    monkeypatch.setattr(settings, "env", "production")
    with pytest.raises(RuntimeError, match="Local Slack sign-in"):
        create_app()


def test_rejects_shared_mode_and_mismatched_origins(monkeypatch, app):
    monkeypatch.setattr(settings, "local_dropbox_oauth", True)
    monkeypatch.setattr(settings, "redis_url", None)
    with pytest.raises(RuntimeError, match="Local user Dropbox OAuth"):
        create_app()
    monkeypatch.setattr(settings, "local_dropbox_oauth", False)
    monkeypatch.setattr(
        settings, "dropbox_user_redirect_uri", "https://127.0.0.1:8000/v1/auth/dropbox/callback"
    )
    with pytest.raises(RuntimeError, match="Local user Dropbox OAuth"):
        create_app()
