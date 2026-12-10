import json
import logging
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from io import BytesIO
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

import pytest
import requests
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app.auth.crypto import TokenCipher, hash_state
from app.auth.slack import SESSION_COOKIE
from app.core.config import settings
from app.integrations import trello_oauth as oauth
from app.main import create_app

REAL_REQUEST_TOKEN = oauth.OAuth1Session.fetch_request_token
REAL_ACCESS_TOKEN = oauth.OAuth1Session.fetch_access_token
REAL_GET = oauth.OAuth1Session.get


@pytest.fixture
def client(monkeypatch):
    for key, value in {
        "env": "development", "local_slack_sign_in": True, "local_dropbox_oauth": False,
        "local_user_dropbox_oauth": True, "local_user_calendar_oauth": True,
        "local_user_trello_oauth": True,
        "slack_client_id": "slack-client", "slack_client_secret": "slack-secret",
        "slack_session_secret": "s" * 40,
        "slack_redirect_uri": "https://localhost:8000/v1/auth/slack/callback",
        "dropbox_app_key": "dropbox-key",
        "dropbox_user_redirect_uri": "https://localhost:8000/v1/auth/dropbox/callback",
        "google_client_id": "google-client", "google_client_secret": "google-secret",
        "google_calendar_redirect_uri": "https://localhost:8000/v1/auth/calendar/callback",
        "trello_api_key": "key", "trello_app_secret": "secret",
        "trello_user_redirect_uri": "https://localhost:8000/v1/auth/trello/callback",
        "token_encryption_key": Fernet.generate_key().decode(),
    }.items():
        monkeypatch.setattr(settings, key, value)
    app = create_app()
    request_result = {
        "oauth_token": "temporary-token", "oauth_token_secret": "temporary-secret",
        "oauth_callback_confirmed": "true",
    }
    access_result = {"oauth_token": "private-token", "oauth_token_secret": "private-secret"}
    member = {"id": "member-id", "fullName": "Trello User"}
    calls = []

    def request_token(self, url, **kwargs):
        calls.append(("request", url, kwargs))
        return request_result.copy()

    def access_token(self, url, **kwargs):
        calls.append(("access", url, kwargs))
        return access_result.copy()

    def get_member(self, url, **kwargs):
        calls.append(("member", url, kwargs))
        response = requests.Response()
        response.status_code = 200
        response._content = json.dumps(member).encode()
        return response

    monkeypatch.setattr(oauth.OAuth1Session, "fetch_request_token", request_token)
    monkeypatch.setattr(oauth.OAuth1Session, "fetch_access_token", access_token)
    monkeypatch.setattr(oauth.OAuth1Session, "get", get_member)
    with TestClient(app, base_url="https://localhost:8000", client=("127.0.0.1", 1)) as c:
        yield c, request_result, access_result, member, calls


def sign_in(client, name="alice"):
    token, session = client.app.state.local_slack_store.create_session("team", name)
    client.cookies.set(SESSION_COOKIE, token)
    return session


def start(client, session):
    response = client.post(
        "/v1/connections/trello/start", headers={"X-CSRF-Token": session.csrf_token}
    )
    assert response.status_code == 200
    params = parse_qs(urlsplit(response.json()["authorization_url"]).query)
    assert params["scope"] == ["read,write"]
    assert params["expiration"] == ["1day"]
    return params["oauth_token"][0]


def finish(client, token, **params):
    return client.get(
        "/v1/auth/trello/callback",
        params={"oauth_token": token, "oauth_verifier": "verifier", **params},
        headers={"sec-fetch-site": "cross-site", "sec-fetch-mode": "navigate",
                 "sec-fetch-dest": "document"},
        follow_redirects=True,
    )


def test_connection_and_replay(client):
    c, _, _, _, calls = client
    assert c.get("/v1/connections/trello").status_code == 401
    session = sign_in(c)
    assert c.get("/v1/connections/trello").json() == {"status": "not_connected"}
    assert c.post("/v1/connections/trello/start").status_code == 403
    token = start(c, session)
    transaction = c.app.state.user_connection_store._transactions[hash_state(token)]
    assert TokenCipher().decrypt(transaction.verifier_encrypted, session.user_id) == "temporary-secret"
    response = finish(c, token)
    assert response.status_code == 200
    assert response.url.path == "/v1/connections" and response.url.params["connected"] == "trello"
    assert c.get("/v1/connections/trello").json() == {"status": "connected", "account_name": "Trello User"}
    stored = c.app.state.user_connection_store.get_connection(session.user_id, "issues")
    payload = json.loads(TokenCipher().decrypt(stored.refresh_token_encrypted, session.user_id))
    assert payload["token"] == "private-token"
    assert payload["token_secret"] == "private-secret"
    assert "private-token" not in repr(stored) + response.text
    assert finish(c, token).status_code == 400
    assert [call[0] for call in calls] == ["request", "access", "member"]
    sign_in(c, "bob")
    assert c.get("/v1/connections/trello").json() == {"status": "not_connected"}


def test_trello_disconnect_uses_signed_request_and_retries(client, monkeypatch):
    c, _, _, _, _ = client
    alice = sign_in(c)
    assert finish(c, start(c, alice)).status_code == 200
    upstream = Mock(status_code=503)
    signed = Mock()
    signed.delete.return_value = upstream
    factory = Mock(return_value=signed)
    monkeypatch.setattr(oauth, "client", factory)
    headers = {"X-CSRF-Token": alice.csrf_token}
    response = c.post("/v1/connections/trello/disconnect", headers=headers)
    assert response.status_code == 502
    assert c.get("/v1/connections/trello").json() == {"status": "revocation_pending"}
    assert factory.call_args.kwargs["resource_owner_key"] == "private-token"
    assert signed.delete.call_args.kwargs["allow_redirects"] is False
    upstream.status_code = 200
    response = c.post("/v1/connections/trello/disconnect", headers=headers)
    assert response.json() == {"status": "disconnected", "provider_revocation": "confirmed"}
    assert c.app.state.user_connection_store._connections[(alice.user_id, "issues")].refresh_token_encrypted == ""
    assert c.get("/v1/connections/trello").json() == {"status": "not_connected"}


def test_local_picker_uses_the_connected_users_lists(client, monkeypatch):
    c, _, _, _, _ = client
    session = sign_in(c)
    token = start(c, session)
    assert finish(c, token).status_code == 200
    upstream = requests.Response()
    upstream.status_code = 200
    upstream.raw = BytesIO(json.dumps([{
        "name": "Board", "lists": [{"id": "a" * 24, "name": "To do"}],
    }]).encode())
    signed_client = Mock()
    signed_client.get.return_value = upstream
    factory = Mock(return_value=signed_client)
    monkeypatch.setattr("app.integrations.user_trello.OAuth1Session", factory)
    result = c.get("/v1/connections/trello/lists")
    assert result.json() == {"lists": [{"id": "a" * 24, "name": "To do", "board": "Board"}]}
    assert factory.call_args.kwargs["resource_owner_key"] == "private-token"
    assert c.get("/v1/trello-picker").status_code == 200


def test_user_session_provider_and_expiry_isolation(client):
    c, _, _, _, calls = client
    alice = sign_in(c)
    token = start(c, alice)
    assert c.get("/v1/auth/calendar/callback", params={"state": token}).status_code == 400
    original = c.cookies.get(SESSION_COOKIE)
    sign_in(c, "bob")
    assert finish(c, token).status_code == 400
    sign_in(c, "alice")
    assert finish(c, token).status_code == 400
    c.cookies.set(SESSION_COOKIE, original)
    store = c.app.state.user_connection_store
    key = hash_state(token)
    store._transactions[key] = replace(
        store._transactions[key], expires_at=datetime.now(UTC) - timedelta(seconds=1)
    )
    assert finish(c, token).status_code == 400
    assert [call[0] for call in calls] == ["request"]


@pytest.mark.parametrize("failure", ["denied", "missing_verifier", "bad_token", "bad_member"])
def test_failures_do_not_connect(client, failure):
    c, _, access, member, _ = client
    session = sign_in(c)
    token = start(c, session)
    if failure == "denied":
        response = c.get("/v1/auth/trello/callback", params={"denied": token})
        assert response.status_code == 400
        assert finish(c, token).status_code == 400
    elif failure == "missing_verifier":
        assert c.get("/v1/auth/trello/callback", params={"oauth_token": token}).status_code == 400
    elif failure == "bad_token":
        access["oauth_token_secret"] = ""
        assert finish(c, token).status_code == 502
    else:
        member["id"] = ""
        assert finish(c, token).status_code == 502
    assert c.app.state.user_connection_store.get_connection(session.user_id, "issues") is None


def test_missing_key_and_invalid_callback_confirmation(client, monkeypatch):
    c, result, _, _, calls = client
    session = sign_in(c)
    monkeypatch.setattr(settings, "token_encryption_key", None)
    assert c.post("/v1/connections/trello/start", headers={"X-CSRF-Token": session.csrf_token}).status_code == 503
    assert not calls
    monkeypatch.setattr(settings, "token_encryption_key", Fernet.generate_key().decode())
    result["oauth_callback_confirmed"] = "false"
    assert c.post("/v1/connections/trello/start", headers={"X-CSRF-Token": session.csrf_token}).status_code == 502


def test_logout_during_exchange_does_not_connect(client, monkeypatch):
    c, _, _, _, _ = client
    session = sign_in(c)
    token = start(c, session)
    cookie = c.cookies.get(SESSION_COOKIE)

    def exchange(self, url, **kwargs):
        c.app.state.local_slack_store.revoke_session(cookie)
        return {"oauth_token": "token", "oauth_token_secret": "secret"}

    monkeypatch.setattr(oauth.OAuth1Session, "fetch_access_token", exchange)
    assert finish(c, token).status_code == 401
    assert c.app.state.user_connection_store.get_connection(session.user_id, "issues") is None


@pytest.mark.parametrize("stage", ["request", "access", "member"])
def test_provider_errors_do_not_expose_credentials(client, monkeypatch, stage):
    c, _, _, _, _ = client
    session = sign_in(c)
    if stage != "request":
        token = start(c, session)

    def fail(*args, **kwargs):
        raise requests.ConnectionError("private-token private-secret")

    methods = {"request": "fetch_request_token", "access": "fetch_access_token", "member": "get"}
    monkeypatch.setattr(oauth.OAuth1Session, methods[stage], fail)
    if stage == "request":
        response = c.post(
            "/v1/connections/trello/start", headers={"X-CSRF-Token": session.csrf_token}
        )
    else:
        response = finish(c, token)
    assert response.status_code == 502
    assert "private-token" not in response.text
    assert "private-secret" not in response.text
    assert c.app.state.user_connection_store.get_connection(session.user_id, "issues") is None


def test_expired_connection_is_not_reported_connected(client):
    c, _, _, _, _ = client
    session = sign_in(c)
    assert finish(c, start(c, session)).status_code == 200
    store = c.app.state.user_connection_store
    connection = store.get_connection(session.user_id, "issues")
    payload = json.loads(TokenCipher().decrypt(connection.refresh_token_encrypted, session.user_id))
    payload["expires_at"] = (datetime.now(UTC) - timedelta(seconds=1)).isoformat()
    store.save_connection(replace(
        connection, refresh_token_encrypted=TokenCipher().encrypt(json.dumps(payload), session.user_id)
    ))
    assert c.get("/v1/connections/trello").json()["status"] == "reauth_required"


def test_configuration_and_sensitive_debug_logs(client, monkeypatch):
    assert logging.getLogger("requests_oauthlib.oauth1_auth").level >= logging.INFO
    assert logging.getLogger("requests_oauthlib.oauth1_session").level >= logging.INFO
    monkeypatch.setattr(settings, "trello_user_redirect_uri", "https://127.0.0.1:8000/v1/auth/trello/callback")
    with pytest.raises(RuntimeError, match="Trello OAuth"):
        create_app()


def test_real_oauth_library_signs_each_step(client, monkeypatch):
    c, _, _, _, _ = client
    monkeypatch.setattr(oauth.OAuth1Session, "fetch_request_token", REAL_REQUEST_TOKEN)
    monkeypatch.setattr(oauth.OAuth1Session, "fetch_access_token", REAL_ACCESS_TOKEN)
    monkeypatch.setattr(oauth.OAuth1Session, "get", REAL_GET)
    signed_requests = []

    def send(self, request, **kwargs):
        signed_requests.append(request)
        response = requests.Response()
        response.status_code = 200
        response.url = request.url
        response.request = request
        if request.url == oauth.REQUEST_TOKEN_URL:
            response._content = (
                b"oauth_token=temporary-token&oauth_token_secret=temporary-secret"
                b"&oauth_callback_confirmed=true"
            )
        elif request.url == oauth.ACCESS_TOKEN_URL:
            response._content = b"oauth_token=private-token&oauth_token_secret=private-secret"
        else:
            response._content = b'{"id":"member-id","fullName":"Trello User"}'
        return response

    monkeypatch.setattr(requests.Session, "send", send)
    session = sign_in(c)
    assert finish(c, start(c, session)).status_code == 200
    assert len(signed_requests) == 3
    headers = [
        r.headers["Authorization"].decode() if isinstance(r.headers["Authorization"], bytes)
        else r.headers["Authorization"]
        for r in signed_requests
    ]
    assert all("oauth_signature=" in header for header in headers)
    assert "oauth_callback=" in headers[0]
    assert 'oauth_token="temporary-token"' in headers[1]
    assert 'oauth_verifier="verifier"' in headers[1]
    assert 'oauth_token="private-token"' in headers[2]
