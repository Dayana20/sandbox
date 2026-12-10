import time
from urllib.parse import parse_qs, urlsplit

import pytest
from authlib.jose import JsonWebKey, jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from starlette.responses import RedirectResponse

from app.auth.slack import SESSION_COOKIE, TEAM_CLAIM, USER_CLAIM
from app.auth import slack
from app.core.config import settings
from app.main import create_app


@pytest.fixture
def slack_app(monkeypatch):
    monkeypatch.setattr(settings, "env", "development")
    monkeypatch.setattr(settings, "local_dropbox_oauth", False)
    monkeypatch.setattr(settings, "local_slack_sign_in", True)
    monkeypatch.setattr(settings, "slack_client_id", "client-id")
    monkeypatch.setattr(settings, "slack_client_secret", "client-secret")
    monkeypatch.setattr(settings, "slack_session_secret", "s" * 40)
    monkeypatch.setattr(
        settings, "slack_redirect_uri", "http://localhost:8000/v1/auth/slack/callback"
    )
    return create_app()


@pytest.fixture
def slack_client(slack_app, monkeypatch):
    oauth = slack_app.state.slack_oauth
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_pem = key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    private_pem = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    public_key = JsonWebKey.import_key(public_pem, {"kid": "test-key"}).as_dict()
    metadata = {
        "issuer": "https://slack.com",
        "authorization_endpoint": "https://slack.com/openid/connect/authorize",
        "token_endpoint": "https://slack.com/api/openid.connect.token",
        "jwks_uri": "https://slack.com/openid/connect/keys",
        "id_token_signing_alg_values_supported": ["RS256"],
    }
    token_claims = {}

    async def load_metadata():
        return metadata

    async def fetch_jwk_set(force=False):
        return {"keys": [public_key]}

    async def fetch_access_token(**kwargs):
        now = int(time.time())
        claims = {
            "iss": "https://slack.com",
            "sub": "U123",
            "aud": "client-id",
            "iat": now,
            "exp": now + 300,
            "nonce": token_claims["nonce"],
            TEAM_CLAIM: "T123",
            USER_CLAIM: "U123",
        }
        claims.update(token_claims.get("overrides", {}))
        signed = jwt.encode({"alg": "RS256", "kid": "test-key"}, claims, private_pem)
        return {"id_token": signed.decode("ascii"), "access_token": "test-provider-token"}

    monkeypatch.setattr(oauth, "load_server_metadata", load_metadata)
    monkeypatch.setattr(oauth, "fetch_jwk_set", fetch_jwk_set)
    monkeypatch.setattr(oauth, "fetch_access_token", fetch_access_token)
    with TestClient(
        slack_app, base_url="http://localhost:8000", client=("127.0.0.1", 1234)
    ) as client:
        yield client, token_claims


def start_sign_in(client, token_claims):
    response = client.get("/v1/auth/slack/start", follow_redirects=False)
    assert response.status_code == 302
    location = urlsplit(response.headers["location"])
    assert location.netloc == "slack.com"
    params = parse_qs(location.query)
    assert params["scope"] == ["openid profile"]
    token_claims["nonce"] = params["nonce"][0]
    return params["state"][0]


def finish_sign_in(client, state):
    return client.get(
        "/v1/auth/slack/callback",
        params={"state": state, "code": "test-code"},
        follow_redirects=False,
    )


def test_sign_in_me_logout_and_replay(slack_client):
    client, claims = slack_client
    assert client.get("/v1/me").status_code == 401
    state = start_sign_in(client, claims)
    response = finish_sign_in(client, state)
    assert response.status_code == 303
    assert response.headers["location"] == "/v1/me"
    assert "HttpOnly" in response.headers["set-cookie"]
    assert "SameSite=lax" in response.headers["set-cookie"]
    assert "test-code" not in response.headers["location"]
    session_token = client.cookies.get(SESSION_COOKIE)
    me = client.get("/v1/me")
    assert me.headers["cache-control"] == "no-store"
    body = me.json()
    assert body["id"] == "slack:T123:U123"
    assert body["slack_team_id"] == "T123"
    assert body["slack_user_id"] == "U123"
    assert client.post("/v1/auth/logout").status_code == 403
    assert client.post("/v1/auth/logout", headers={"X-CSRF-Token": "wrong"}).status_code == 403
    assert client.post("/v1/auth/logout", headers={"X-CSRF-Token": body["csrf_token"]}).status_code == 204
    client.cookies.set(SESSION_COOKIE, session_token, domain="localhost.local", path="/")
    assert client.get("/v1/me").status_code == 401
    assert finish_sign_in(client, state).status_code == 400


@pytest.mark.parametrize(
    "overrides",
    [
        {"iss": "https://evil.example"},
        {"aud": "other-client"},
        {"nonce": "incorrect"},
        {"exp": 1},
        {TEAM_CLAIM: ""},
        {USER_CLAIM: "other-user"},
    ],
)
def test_invalid_identity_token_does_not_create_session(slack_client, overrides):
    client, claims = slack_client
    state = start_sign_in(client, claims)
    claims["overrides"] = overrides
    assert finish_sign_in(client, state).status_code == 400
    assert client.get("/v1/me").status_code == 401


def test_wrong_state_and_transaction_replay(slack_client):
    client, claims = slack_client
    state = start_sign_in(client, claims)
    assert finish_sign_in(client, "wrong").status_code == 400
    assert client.get("/v1/me").status_code == 401
    assert finish_sign_in(client, state).status_code == 303
    assert finish_sign_in(client, state).status_code == 400


def test_browser_callback_accepts_cross_site_navigation_only(slack_client):
    client, claims = slack_client
    state = start_sign_in(client, claims)
    headers = {
        "sec-fetch-site": "cross-site",
        "sec-fetch-mode": "navigate",
        "sec-fetch-dest": "document",
    }
    assert client.get(
        "/v1/me", headers={"sec-fetch-site": "cross-site", "sec-fetch-mode": "cors"}
    ).status_code == 403
    assert client.get(
        "/v1/auth/slack/callback", params={"state": state, "code": "test-code"},
        headers=headers, follow_redirects=False,
    ).status_code == 303


def test_browser_can_follow_callback_redirect_to_me(slack_client):
    client, claims = slack_client
    state = start_sign_in(client, claims)
    headers = {
        "sec-fetch-site": "cross-site",
        "sec-fetch-mode": "navigate",
        "sec-fetch-dest": "document",
    }
    response = client.get(
        "/v1/auth/slack/callback", params={"state": state, "code": "test-code"},
        headers=headers, follow_redirects=True,
    )
    assert response.status_code == 200
    assert response.json()["slack_user_id"] == "U123"


def test_missing_browser_state_cannot_complete(slack_client):
    client, claims = slack_client
    state = start_sign_in(client, claims)
    client.cookies.clear()
    assert finish_sign_in(client, state).status_code == 400
    assert client.get("/v1/me").status_code == 401


def test_expired_transaction_and_session(slack_client, monkeypatch):
    client, claims = slack_client
    state = start_sign_in(client, claims)
    original = slack.time.monotonic
    now = original()
    monkeypatch.setattr(slack.time, "monotonic", lambda: now + 301)
    assert finish_sign_in(client, state).status_code == 400
    state = start_sign_in(client, claims)
    assert finish_sign_in(client, state).status_code == 303
    monkeypatch.setattr(slack.time, "monotonic", lambda: now + 301 + slack.SESSION_SECONDS)
    assert client.get("/v1/me").status_code == 401


def test_rejects_bad_token_signature(slack_client, monkeypatch):
    client, claims = slack_client
    state = start_sign_in(client, claims)
    oauth = client.app.state.slack_oauth
    wrong_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    wrong_pem = wrong_key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    wrong_jwk = JsonWebKey.import_key(wrong_pem, {"kid": "test-key"}).as_dict()

    async def wrong_jwk_set(force=False):
        return {"keys": [wrong_jwk]}

    monkeypatch.setattr(oauth, "fetch_jwk_set", wrong_jwk_set)
    assert finish_sign_in(client, state).status_code == 400
    assert client.get("/v1/me").status_code == 401


def test_session_and_transaction_do_not_survive_restart(slack_app, slack_client):
    client, claims = slack_client
    state = start_sign_in(client, claims)
    assert finish_sign_in(client, state).status_code == 303
    session_token = client.cookies.get(SESSION_COOKIE)
    new_app = create_app()
    with TestClient(new_app, base_url="http://localhost:8000", client=("127.0.0.1", 1234)) as fresh:
        fresh.cookies.set(SESSION_COOKIE, session_token)
        assert fresh.get("/v1/me").status_code == 401
        assert finish_sign_in(fresh, state).status_code == 400


def test_rejects_nonlocal_and_production(slack_app, monkeypatch):
    with TestClient(slack_app, base_url="http://localhost:8000", client=("192.0.2.1", 1234)) as client:
        assert client.get("/v1/me").status_code == 403
    monkeypatch.setattr(settings, "env", "production")
    with pytest.raises(RuntimeError, match="Local Slack sign-in"):
        create_app()


def test_local_https_sets_secure_cookies_and_rejects_http(slack_app, monkeypatch):
    monkeypatch.setattr(
        settings, "slack_redirect_uri", "https://localhost:8000/v1/auth/slack/callback"
    )
    app = create_app()
    captured = {}

    async def start(request, redirect_uri, state):
        captured["state"] = state
        request.session["test-state"] = state
        return RedirectResponse("https://slack.com/", status_code=302)

    async def finish(request, **kwargs):
        assert request.session["test-state"] == request.query_params["state"]
        return {"userinfo": {"sub": "U123", TEAM_CLAIM: "T123", USER_CLAIM: "U123"}}

    monkeypatch.setattr(app.state.slack_oauth, "authorize_redirect", start)
    monkeypatch.setattr(app.state.slack_oauth, "authorize_access_token", finish)
    with TestClient(app, base_url="https://localhost:8000", client=("127.0.0.1", 1234)) as client:
        started = client.get("/v1/auth/slack/start", follow_redirects=False)
        assert "secure" in started.headers["set-cookie"].lower()
        finished = finish_sign_in(client, captured["state"])
        assert finished.status_code == 303
        assert "secure" in finished.headers["set-cookie"].lower()
        assert client.get("/v1/me").status_code == 200
    with TestClient(app, base_url="http://localhost:8000", client=("127.0.0.1", 1234)) as client:
        assert client.get("/v1/auth/slack/start").status_code == 403


def test_sign_in_lands_on_the_connect_page_when_it_is_mounted(slack_client):
    # A new user's next step is connecting their accounts; without the page, /v1/me as before
    # (test_sign_in_me_logout_and_replay).
    client, claims = slack_client
    client.app.state.connections_page = True
    response = finish_sign_in(client, start_sign_in(client, claims))
    assert response.status_code == 303
    assert response.headers["location"] == "/v1/connections"
