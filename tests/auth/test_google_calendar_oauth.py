import time
from urllib.parse import parse_qs, urlsplit

import pytest
from authlib.jose import jwt
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from app.auth.crypto import TokenCipher
from app.auth.slack import SESSION_COOKIE
from app.core.config import settings
from app.integrations import google_calendar_oauth as oauth
from app.main import create_app

VERIFY_GOOGLE_ID_TOKEN = oauth.id_token.verify_oauth2_token


@pytest.fixture
def client(monkeypatch):
    for key, value in {
        "env": "development", "local_slack_sign_in": True, "local_dropbox_oauth": False,
        "local_user_dropbox_oauth": True, "local_user_calendar_oauth": True,
        "slack_client_id": "slack-client", "slack_client_secret": "slack-secret",
        "slack_session_secret": "s" * 40,
        "slack_redirect_uri": "https://localhost:8000/v1/auth/slack/callback",
        "dropbox_user_redirect_uri": "https://localhost:8000/v1/auth/dropbox/callback",
        "dropbox_app_key": "dropbox-key",
        "google_client_id": "google-client", "google_client_secret": "google-secret",
        "google_calendar_redirect_uri": "https://localhost:8000/v1/auth/calendar/callback",
        "token_encryption_key": Fernet.generate_key().decode(),
    }.items():
        monkeypatch.setattr(settings, key, value)
    app = create_app()
    token = {
        "refresh_token": "private-refresh", "id_token": "signed-id-token",
        "scope": "openid https://www.googleapis.com/auth/userinfo.email " + oauth.CALENDAR_SCOPE,
    }
    claims = {"sub": "google-user", "email": "test@example.com", "email_verified": True}
    calls = []

    def exchange(self, url, **kwargs):
        calls.append(kwargs)
        return token.copy()

    def verify(identity_token, request, audience):
        assert identity_token == "signed-id-token"
        assert audience == "google-client"
        return claims.copy()

    monkeypatch.setattr(oauth.OAuth2Session, "fetch_token", exchange)
    monkeypatch.setattr(oauth.id_token, "verify_oauth2_token", verify)
    with TestClient(app, base_url="https://localhost:8000", client=("127.0.0.1", 1)) as c:
        yield c, token, claims, calls


def sign_in(client, name="alice"):
    token, session = client.app.state.local_slack_store.create_session("team", name)
    client.cookies.set(SESSION_COOKIE, token)
    return session


def start(client, session, claims):
    response = client.post(
        "/v1/connections/calendar/start", headers={"X-CSRF-Token": session.csrf_token}
    )
    assert response.status_code == 200
    params = parse_qs(urlsplit(response.json()["authorization_url"]).query)
    assert params["code_challenge_method"] == ["S256"]
    assert params["access_type"] == ["offline"]
    assert params["redirect_uri"] == ["https://localhost:8000/v1/auth/calendar/callback"]
    assert oauth.CALENDAR_SCOPE in params["scope"][0].split()
    claims["nonce"] = params["nonce"][0]
    return params["state"][0]


def finish(client, state, *, path="/v1/auth/calendar/callback"):
    return client.get(
        path, params={"state": state, "code": "test-code"}, follow_redirects=True,
        headers={"sec-fetch-site": "cross-site", "sec-fetch-mode": "navigate",
                 "sec-fetch-dest": "document"},
    )


def test_connection_and_replay(client):
    c, _, claims, calls = client
    assert c.get("/v1/connections/calendar").status_code == 401
    session = sign_in(c)
    assert c.get("/v1/connections/calendar").json() == {"status": "not_connected"}
    assert c.post("/v1/connections/calendar/start").status_code == 403
    state = start(c, session, claims)
    result = finish(c, state)
    assert result.status_code == 200
    assert result.url.path == "/v1/connections" and result.url.params["connected"] == "calendar"
    assert c.get("/v1/connections/calendar").json() == {"status": "connected", "account_name": "test@example.com"}
    assert "private-refresh" not in result.text
    stored = c.app.state.user_connection_store.get_connection(session.user_id, "calendar")
    assert TokenCipher().decrypt(stored.refresh_token_encrypted, session.user_id) == "private-refresh"
    assert "private-refresh" not in repr(stored)
    assert calls[0]["code_verifier"]
    assert finish(c, state).status_code == 400
    assert len(calls) == 1
    sign_in(c, "bob")
    assert c.get("/v1/connections/calendar").json() == {"status": "not_connected"}


def test_calendar_disconnect_is_local_only(client, monkeypatch):
    c, _, claims, _ = client
    alice = sign_in(c)
    state = start(c, alice, claims)
    assert finish(c, state).status_code == 200
    pending_state = start(c, alice, claims)
    assert c.post("/v1/connections/calendar/disconnect").status_code == 403
    result = c.post(
        "/v1/connections/calendar/disconnect", headers={"X-CSRF-Token": alice.csrf_token}
    )
    assert result.status_code == 200
    assert result.json()["provider_revocation"] == "manual"
    assert c.get("/v1/connections/calendar").json()["status"] == "not_connected"
    assert finish(c, pending_state).status_code == 400
    assert c.app.state.user_connection_store._connections[(alice.user_id, "calendar")].refresh_token_encrypted == ""
    assert finish(c, start(c, alice, claims)).status_code == 200


@pytest.mark.parametrize("bad_claims", [
    {"nonce": "wrong"}, {"sub": ""}, {"email_verified": False}, {"email": ""},
])
def test_bad_identity_does_not_connect(client, bad_claims):
    c, _, claims, _ = client
    session = sign_in(c)
    state = start(c, session, claims)
    claims.update(bad_claims)
    assert finish(c, state).status_code == 502
    assert c.get("/v1/connections/calendar").json()["status"] == "not_connected"


def test_mismatched_user_session_and_provider_cannot_consume(client):
    c, _, claims, calls = client
    alice = sign_in(c)
    state = start(c, alice, claims)
    assert finish(c, state, path="/v1/auth/dropbox/callback").status_code == 400
    sign_in(c, "bob")
    assert finish(c, state).status_code == 400
    sign_in(c, "alice")
    assert finish(c, state).status_code == 400
    assert not calls


def test_missing_permissions_or_refresh_fail_closed(client):
    c, token, claims, _ = client
    session = sign_in(c)
    state = start(c, session, claims)
    token["scope"] = "openid email"
    assert finish(c, state).status_code == 403
    state = start(c, session, claims)
    token["refresh_token"] = ""
    assert finish(c, state).status_code == 502
    assert c.get("/v1/connections/calendar").json()["status"] == "not_connected"


def test_invalid_id_token_does_not_connect(client, monkeypatch):
    c, _, claims, _ = client
    session = sign_in(c)
    state = start(c, session, claims)

    def invalid(*args):
        raise ValueError("untrusted identity token")

    monkeypatch.setattr(oauth.id_token, "verify_oauth2_token", invalid)
    assert finish(c, state).status_code == 502
    assert c.get("/v1/connections/calendar").json()["status"] == "not_connected"


@pytest.mark.parametrize("audience", ["google-client", "wrong-client"])
def test_real_signature_and_audience_verification(client, monkeypatch, audience):
    c, token, claims, _ = client
    session = sign_in(c)
    state = start(c, session, claims)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    public = key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    ).decode()
    now = int(time.time())
    token["id_token"] = jwt.encode(
        {"alg": "RS256", "kid": "test-key"},
        {**claims, "iss": "https://accounts.google.com", "aud": audience,
         "iat": now, "exp": now + 300},
        private,
    ).decode()
    monkeypatch.setattr(oauth.id_token, "verify_oauth2_token", VERIFY_GOOGLE_ID_TOKEN)
    monkeypatch.setattr(oauth.id_token, "_fetch_certs", lambda request, certs_url: {"test-key": public})
    result = finish(c, state)
    assert result.status_code == (200 if audience == "google-client" else 502)


def test_logout_during_exchange_prevents_connection(client, monkeypatch):
    c, _, claims, _ = client
    session = sign_in(c)
    state = start(c, session, claims)
    token = c.cookies.get(SESSION_COOKIE)

    def verify(*args):
        c.app.state.local_slack_store.revoke_session(token)
        return claims.copy()

    monkeypatch.setattr(oauth.id_token, "verify_oauth2_token", verify)
    assert finish(c, state).status_code == 401
    assert c.app.state.user_connection_store.get_connection(session.user_id, "calendar") is None


def test_rejects_mismatched_origin(client, monkeypatch):
    monkeypatch.setattr(
        settings, "google_calendar_redirect_uri",
        "https://127.0.0.1:8000/v1/auth/calendar/callback",
    )
    with pytest.raises(RuntimeError, match="calendar OAuth"):
        create_app()
