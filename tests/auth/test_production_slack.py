import io
import json
import os
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

import pytest
import requests
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from starlette.requests import Request
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from starlette.responses import RedirectResponse

from app.auth.slack import SESSION_COOKIE, TEAM_CLAIM, USER_CLAIM
from app.auth.connection_store import ProviderConnection
from app.auth.crypto import TokenCipher, hash_state
from app.auth.errors import Unauthenticated
from app.auth.provider_oauth import save_provider_connection
from app.core.config import settings
from app.db.models import Base, CliCredential, User
from app.main import create_app
from tests.fakes import FakeDocumentStorage


@pytest.fixture
def production_settings(monkeypatch, tmp_path):
    values = {
        "env": "production", "auth_mode": "session", "local_slack_sign_in": False,
        "local_auth_database": False, "local_dropbox_oauth": False,
        "local_user_dropbox_oauth": False, "local_user_calendar_oauth": False,
        "local_user_trello_oauth": False, "production_slack_sign_in": True,
        "production_auth_origin": "https://129.80.227.209",
        "production_user_dropbox_oauth": False, "production_user_trello_oauth": False,
        "production_user_calendar_oauth": False,
        "database_url": "postgresql+psycopg://user:password@db/test",
        "token_encryption_key": Fernet.generate_key().decode(),
        "slack_client_id": "client", "slack_client_secret": "secret",
        "slack_session_secret": "s" * 40, "slack_allowed_workspace_ids": "T123,T456",
        "slack_redirect_uri": "https://129.80.227.209/v1/auth/slack/callback",
    }
    for key, value in values.items():
        monkeypatch.setattr(settings, key, value)
    test_url = os.getenv("AUTH_TEST_DATABASE_URL")
    if test_url:
        schema = "production_auth_test_" + uuid.uuid4().hex
        admin = create_engine(test_url)
        with admin.begin() as connection:
            connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        engine = create_engine(test_url, connect_args={"options": f"-csearch_path={schema}"})
    else:
        schema = None
        engine = create_engine(f"sqlite:///{tmp_path / 'production-auth-test.db'}")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr("app.db.session.get_sessionmaker", lambda: sessions)
    yield sessions
    engine.dispose()
    if schema is not None:
        with admin.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin.dispose()


@pytest.mark.parametrize(
    "key,value",
    [
        ("env", "development"), ("auth_mode", "dev"), ("local_slack_sign_in", True),
        ("local_auth_database", True), ("database_url", "sqlite:///local.db"),
        ("database_url", "not-a-url"), ("token_encryption_key", None),
        ("token_encryption_key", "invalid"), ("slack_allowed_workspace_ids", " , "),
        ("slack_session_secret", "short"), ("slack_client_id", ""),
        ("slack_redirect_uri", "http://129.80.227.209/v1/auth/slack/callback"),
        ("slack_redirect_uri", "https://localhost/v1/auth/slack/callback"),
        ("slack_redirect_uri", "https://129.80.227.209/v1/auth/slack/callback?bad=1"),
        ("slack_redirect_uri", "https://129.80.227.209:invalid/v1/auth/slack/callback"),
    ],
)
def test_invalid_production_configuration_fails_closed(production_settings, monkeypatch, key, value):
    monkeypatch.setattr(settings, key, value)
    with pytest.raises(RuntimeError):
        create_app()


def test_production_session_login_restart_and_logout(production_settings, monkeypatch):
    app = create_app()

    async def authorize(request, redirect_uri, state):
        assert redirect_uri == "https://129.80.227.209/v1/auth/slack/callback"
        request.session["state"] = state
        return RedirectResponse("https://slack.com/?state=" + state)

    async def exchange(request, leeway):
        assert request.session["state"] == request.query_params["state"]
        return {"userinfo": {TEAM_CLAIM: "T123", USER_CLAIM: "alice", "sub": "alice"}}

    monkeypatch.setattr(app.state.slack_oauth, "authorize_redirect", authorize)
    monkeypatch.setattr(app.state.slack_oauth, "authorize_access_token", exchange)
    with TestClient(app, base_url="https://129.80.227.209", client=("192.0.2.1", 1)) as client:
        start = client.get("/v1/auth/slack/start", follow_redirects=False)
        assert "secure" in start.headers["set-cookie"].lower()
        state = parse_qs(urlsplit(start.headers["location"]).query)["state"][0]
        result = client.get(
            "/v1/auth/slack/callback", params={"state": state, "code": "code"},
            follow_redirects=False,
        )
        assert result.status_code == 303
        assert "secure" in result.headers["set-cookie"].lower()
        assert "httponly" in result.headers["set-cookie"].lower()
        token = client.cookies.get(SESSION_COOKIE)
        me = client.get("/v1/me").json()
        assert client.get("/v1/whoami").json() == {"id": me["id"]}
        assert client.post("/v1/auth/logout").status_code == 403
    with TestClient(create_app(), base_url="https://129.80.227.209") as client:
        client.cookies.set(SESSION_COOKIE, token)
        assert client.get("/v1/whoami").json() == {"id": me["id"]}
        assert client.post("/v1/auth/logout", headers={"X-CSRF-Token": me["csrf_token"]}).status_code == 204
        client.cookies.set(SESSION_COOKIE, token)
        assert client.get("/v1/whoami").status_code == 401


def test_cli_oauth_http_flow_and_replay(production_settings):
    app = create_app()
    cookie, session = app.state.local_slack_store.create_session("T123", "alice")
    verifier = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
    challenge = "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"
    redirect = "http://127.0.0.1:12345/callback"
    params = {
        "client_id": "syncflow-cli", "response_type": "code", "redirect_uri": redirect,
        "state": "test-client-state", "code_challenge": challenge, "code_challenge_method": "S256",
    }
    with TestClient(app, base_url="https://129.80.227.209") as client:
        client.cookies.set(SESSION_COOKIE, cookie)
        start = client.get("/v1/auth/cli/authorize", params=params, follow_redirects=False)
        assert start.status_code == 303 and start.headers["location"] == "/v1/auth/cli/consent"
        page = client.get(start.headers["location"])
        assert page.status_code == 200 and "frame-ancestors 'none'" in page.headers["content-security-policy"]
        replay_cookie = client.cookies.get("local_slack_oauth")
        assert client.post("/v1/auth/cli/approve").status_code == 403
        approved = client.post("/v1/auth/cli/approve", headers={"X-CSRF-Token": session.csrf_token})
        assert approved.status_code == 200 and approved.headers["cache-control"] == "no-store"
        target = urlsplit(approved.json()["redirect_uri"])
        code = parse_qs(target.query)["code"][0]
        assert target.scheme == "http" and target.netloc == "127.0.0.1:12345"
        assert parse_qs(target.query)["state"] == ["test-client-state"]
        client.cookies.set("local_slack_oauth", replay_cookie)
        assert client.post("/v1/auth/cli/approve", headers={"X-CSRF-Token": session.csrf_token}).status_code == 401
        form = {
            "client_id": "syncflow-cli", "grant_type": "authorization_code",
            "code": code, "redirect_uri": redirect, "code_verifier": verifier,
        }
        assert client.post("/v1/auth/cli/token", data={
            **form, "code_verifier": "a" * 43
        }).json()["error"] == "invalid_grant"
        assert client.post("/v1/auth/cli/token", data={
            **form, "redirect_uri": "http://127.0.0.1:12346/callback"
        }).json()["error"] == "invalid_grant"
        response = client.post("/v1/auth/cli/token", data=form)
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        tokens = response.json()
        assert client.post("/v1/auth/cli/token", data=form).json()["error"] == "invalid_grant"
        assert client.get("/v1/whoami", headers={"Authorization": f"Bearer {tokens['access_token']}"}).json()["id"] == session.user_id
        refresh_form = {
            "client_id": "syncflow-cli", "grant_type": "refresh_token",
            "refresh_token": tokens["refresh_token"],
        }
        rotated = client.post("/v1/auth/cli/token", data=refresh_form)
        assert rotated.status_code == 200
        assert client.post("/v1/auth/cli/revoke", data={
            "client_id": "syncflow-cli", "token": rotated.json()["refresh_token"],
        }).status_code == 200
        assert client.post("/v1/auth/cli/token", data={
            **refresh_form, "refresh_token": rotated.json()["refresh_token"]
        }).json()["error"] == "invalid_grant"
        assert client.get("/v1/whoami", headers={"Authorization": f"Bearer {rotated.json()['access_token']}"}).status_code == 401


def test_cli_oauth_http_refresh_reuse_revokes_family(production_settings):
    app = create_app()
    cookie, session = app.state.local_slack_store.create_session("T123", "alice")
    challenge = "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"
    verifier = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
    redirect = "http://127.0.0.1:12345/callback"
    code = app.state.cli_oauth_store.issue_code(cookie, session.user_id, redirect, challenge)
    with TestClient(app, base_url="https://129.80.227.209") as client:
        response = client.post("/v1/auth/cli/token", data={
            "client_id": "syncflow-cli", "grant_type": "authorization_code", "code": code,
            "redirect_uri": redirect, "code_verifier": verifier,
        })
        assert response.status_code == 200
        tokens = response.json()
        form = {
            "client_id": "syncflow-cli", "grant_type": "refresh_token",
            "refresh_token": tokens["refresh_token"],
        }
        rotated = client.post("/v1/auth/cli/token", data=form).json()
        assert client.post("/v1/auth/cli/token", data=form).json()["error"] == "invalid_grant"
        assert client.post("/v1/auth/cli/token", data={
            **form, "refresh_token": rotated["refresh_token"]
        }).json()["error"] == "invalid_grant"
        assert client.get("/v1/whoami", headers={"Authorization": f"Bearer {rotated['access_token']}"}).status_code == 401


def test_cli_oauth_slack_continuation_and_lost_device(production_settings, monkeypatch):
    app = create_app()

    async def authorize(request, redirect_uri, state):
        request.session["state"] = state
        return RedirectResponse("https://slack.com/?state=" + state)

    async def exchange(request, leeway):
        assert request.session["state"] == request.query_params["state"]
        return {"userinfo": {TEAM_CLAIM: "T123", USER_CLAIM: "alice", "sub": "alice"}}

    monkeypatch.setattr(app.state.slack_oauth, "authorize_redirect", authorize)
    monkeypatch.setattr(app.state.slack_oauth, "authorize_access_token", exchange)
    params = {
        "client_id": "syncflow-cli", "response_type": "code",
        "redirect_uri": "http://127.0.0.1:12345/callback", "state": "state",
        "code_challenge": "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM",
        "code_challenge_method": "S256",
    }
    with TestClient(app, base_url="https://129.80.227.209") as client:
        start = client.get("/v1/auth/cli/authorize", params=params, follow_redirects=False)
        assert start.headers["location"] == "/v1/auth/slack/start"
        slack = client.get(start.headers["location"], follow_redirects=False)
        state = parse_qs(urlsplit(slack.headers["location"]).query)["state"][0]
        callback = client.get("/v1/auth/slack/callback", params={"state": state, "code": "x"}, follow_redirects=False)
        assert callback.headers["location"] == "/v1/auth/cli/consent"
        assert client.get(callback.headers["location"]).status_code == 200
        csrf = client.get("/v1/me").json()["csrf_token"]
        assert client.post("/v1/auth/cli/revoke-other-devices", headers={"X-CSRF-Token": csrf}).status_code == 204
        assert client.post("/v1/auth/cli/approve", headers={"X-CSRF-Token": csrf}).status_code == 401


@pytest.mark.parametrize("changes", [
    {"redirect_uri": "http://evil.example:12345/callback"},
    {"redirect_uri": "http://127.0.0.1:12345/callback?bad=1"},
    {"code_challenge_method": "plain"},
    {"state": ""},
    {"client_id": "other"},
])
def test_cli_oauth_rejects_unsafe_authorization(production_settings, changes):
    app = create_app()
    params = {
        "client_id": "syncflow-cli", "response_type": "code",
        "redirect_uri": "http://127.0.0.1:12345/callback", "state": "state",
        "code_challenge": "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM",
        "code_challenge_method": "S256",
    }
    params.update(changes)
    with TestClient(app, base_url="https://129.80.227.209") as client:
        error = client.get("/v1/auth/cli/authorize", params=params, follow_redirects=False)
        assert error.status_code == 400 and error.headers["cache-control"] == "no-store"
        duplicate = client.post("/v1/auth/cli/token", content="grant_type=x&grant_type=y", headers={
            "content-type": "application/x-www-form-urlencoded"
        })
        assert duplicate.status_code == 400 and duplicate.headers["cache-control"] == "no-store"


def test_cli_credential_is_independent_hashed_and_revocable(production_settings):
    app = create_app()
    cookie, session = app.state.local_slack_store.create_session("T123", "alice")
    other_cookie, other = app.state.local_slack_store.create_session("T123", "bob")
    with TestClient(app, base_url="https://129.80.227.209") as client:
        assert client.get("/v1/auth/cli").status_code == 401
        client.cookies.set(SESSION_COOKIE, cookie)
        page = client.get("/v1/auth/cli")
        assert page.status_code == 200 and page.headers["cache-control"] == "no-store"
        assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
        assert client.post("/v1/auth/cli/credentials").status_code == 403
        result = client.post("/v1/auth/cli/credentials", headers={"X-CSRF-Token": session.csrf_token})
        assert result.status_code == 200 and result.headers["cache-control"] == "no-store"
        token = result.json()["token"]
        expires = datetime.fromisoformat(result.json()["expires_at"])
        assert timedelta(days=6, hours=23) < expires - datetime.now(UTC) <= timedelta(days=7)
        with production_settings() as db:
            row = db.get(CliCredential, hash_state(token))
            assert row is not None and row.user_id == session.user_id
            assert token != row.token_hash
        client.cookies.set(SESSION_COOKIE, other_cookie)
        bearer = {"Authorization": f"Bearer {token}"}
        assert client.get("/v1/whoami", headers=bearer).json() == {"id": session.user_id}
        assert client.get("/v1/whoami", headers={"Authorization": "Bearer invalid"}).status_code == 401
        # A bearer request is not subject to the cookie's CSRF requirement.
        bad_workflow = client.post("/v1/workflows", headers=bearer, json={
            "scenario": "review_readiness", "idempotency_key": "test",
            "inputs": {"project_key": "atlas"},
        })
        assert bad_workflow.status_code == 400
        assert bad_workflow.json()["error"]["code"] == "invalid_request"
        assert client.post("/v1/auth/logout", headers={"X-CSRF-Token": other.csrf_token}).status_code == 204
        assert client.get("/v1/whoami", headers=bearer).status_code == 200
        client.cookies.set(SESSION_COOKIE, cookie)
        assert client.post("/v1/auth/logout", headers={"X-CSRF-Token": session.csrf_token}).status_code == 204
        assert client.get("/v1/whoami", headers=bearer).status_code == 200
    with TestClient(create_app(), base_url="https://129.80.227.209") as client:
        assert client.get("/v1/whoami", headers=bearer).status_code == 200
        assert client.post("/v1/auth/cli/logout", headers=bearer).status_code == 204
        assert client.get("/v1/whoami", headers=bearer).status_code == 401
        assert client.post("/v1/auth/cli/logout", headers=bearer).status_code == 401


def test_revoke_other_devices_requires_browser_csrf_and_preserves_other_users(production_settings):
    from app.db.models import AuditEvent

    app = create_app()
    store = app.state.local_slack_store
    cookie, alice = store.create_session("T123", "alice")
    old_cookie, _ = store.create_session("T123", "alice")
    bob_cookie, bob = store.create_session("T123", "bob")
    alice_cli, _ = store.create_cli_credential(old_cookie, alice.user_id)
    bob_cli, _ = store.create_cli_credential(bob_cookie, bob.user_id)
    connection = ProviderConnection(
        user_id=alice.user_id, provider="storage", account_id="account", account_name="Account",
        scopes=("read",), refresh_token_encrypted="encrypted", status="connected",
    )
    app.state.user_connection_store.save_connection(connection)
    route = "/v1/auth/cli/revoke-other-devices"
    with TestClient(app, base_url="https://129.80.227.209") as client:
        assert client.post(route).status_code == 401
        assert client.post(route, headers={"Authorization": f"Bearer {alice_cli}"}).status_code == 401
        client.cookies.set(SESSION_COOKIE, cookie)
        assert client.post(route).status_code == 403
        assert client.post(route, headers={
            "Authorization": "Bearer invalid", "X-CSRF-Token": alice.csrf_token,
        }).status_code == 401
        assert store.get_session(old_cookie) is not None
        response = client.post(route, headers={"X-CSRF-Token": alice.csrf_token})
        assert response.status_code == 204
        assert response.headers["cache-control"] == "no-store"
        assert client.get("/v1/me").status_code == 200
        assert app.state.user_connection_store.get_connection(alice.user_id, "storage") == connection
        new_cli, _ = store.create_cli_credential(cookie, alice.user_id)
        assert client.get("/v1/whoami", headers={
            "Authorization": f"Bearer {new_cli}",
        }).status_code == 200
        assert client.get("/v1/whoami", headers={
            "Authorization": f"Bearer {alice_cli}",
        }).status_code == 401
        client.cookies.set(SESSION_COOKIE, old_cookie)
        assert client.get("/v1/me").status_code == 401
        client.cookies.set(SESSION_COOKIE, bob_cookie)
        assert client.get("/v1/me").status_code == 200
        assert client.get("/v1/whoami", headers={
            "Authorization": f"Bearer {bob_cli}",
        }).status_code == 200
    with production_settings() as db:
        event = db.query(AuditEvent).filter_by(
            user_id=alice.user_id, action="auth.revoke_other_credentials"
        ).one()
        assert event.outcome == "completed"
        assert alice_cli not in event.target and cookie not in event.target
    with TestClient(create_app(), base_url="https://129.80.227.209") as client:
        client.cookies.set(SESSION_COOKIE, old_cookie)
        assert client.get("/v1/me").status_code == 401
        client.cookies.set(SESSION_COOKIE, cookie)
        assert client.get("/v1/me").status_code == 200


def test_revoke_other_devices_rechecks_session_after_logout(production_settings):
    store = create_app().state.local_slack_store
    cookie, alice = store.create_session("T123", "alice")
    other_cookie, _ = store.create_session("T123", "alice")
    store.revoke_session(cookie)
    with pytest.raises(Unauthenticated):
        store.revoke_other_credentials(cookie, alice.user_id, None)
    assert store.get_session(other_cookie) is not None


def test_revocation_serializes_against_cli_issue_from_lost_session(production_settings, monkeypatch):
    store = create_app().state.local_slack_store
    cookie, alice = store.create_session("T123", "alice")
    old_cookie, _ = store.create_session("T123", "alice")
    locked, release, issue_started = threading.Event(), threading.Event(), threading.Event()
    original = store._lock_active_user

    def lock_user(db, user_id):
        original(db, user_id)
        if threading.current_thread().name.startswith("revocation"):
            locked.set()
            assert release.wait(5)

    def issue():
        issue_started.set()
        return store.create_cli_credential(old_cookie, alice.user_id)

    monkeypatch.setattr(store, "_lock_active_user", lock_user)
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="revocation") as revokers:
        with ThreadPoolExecutor(max_workers=1, thread_name_prefix="issuer") as issuers:
            revocation = revokers.submit(store.revoke_other_credentials, cookie, alice.user_id, None)
            assert locked.wait(5)
            issuance = issuers.submit(issue)
            assert issue_started.wait(5)
            try:
                assert not issuance.done()
            finally:
                release.set()
            revocation.result(timeout=5)
            with pytest.raises(Unauthenticated):
                issuance.result(timeout=5)
    assert store.get_session(cookie) is not None
    assert store.get_session(old_cookie) is None


def test_cli_logout_does_not_revoke_browser_session(production_settings):
    app = create_app()
    cookie, session = app.state.local_slack_store.create_session("T123", "alice")
    with TestClient(app, base_url="https://129.80.227.209") as client:
        client.cookies.set(SESSION_COOKIE, cookie)
        token = client.post("/v1/auth/cli/credentials", headers={
            "X-CSRF-Token": session.csrf_token,
        }).json()["token"]
        assert client.post("/v1/auth/cli/logout", headers={"Authorization": f"Bearer {token}"}).status_code == 204
        assert client.get("/v1/whoami").json() == {"id": session.user_id}
        assert client.post("/v1/auth/cli/logout", headers={
            "X-CSRF-Token": session.csrf_token,
        }).status_code == 401


@pytest.mark.parametrize("reason", ["expired", "disabled", "workspace"])
def test_cli_credentials_fail_closed(production_settings, reason):
    app = create_app()
    cookie, session = app.state.local_slack_store.create_session("T123", "alice")
    with TestClient(app, base_url="https://129.80.227.209") as client:
        client.cookies.set(SESSION_COOKIE, cookie)
        token = client.post("/v1/auth/cli/credentials", headers={
            "X-CSRF-Token": session.csrf_token,
        }).json()["token"]
        if reason == "workspace":
            app.state.slack_allowed_workspace_ids = frozenset({"other"})
        else:
            with production_settings.begin() as db:
                if reason == "expired":
                    row = db.query(CliCredential).one()
                    row.expires_at = datetime.now(UTC) - timedelta(seconds=1)
                else:
                    db.get(User, session.user_id).disabled_at = datetime.now(UTC)
        assert client.get("/v1/whoami", headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_projects_use_only_the_requesting_users_dropbox(production_settings, monkeypatch):
    monkeypatch.setattr(settings, "dropbox_app_key", "app-key")
    shared = Mock(side_effect=AssertionError("Shared Dropbox must not be used"))
    monkeypatch.setattr("app.dependencies.get_document_storage", shared)
    storages = {name: FakeDocumentStorage() for name in ("alice", "bob")}
    for name, storage in storages.items():
        storage.create_folder(f"/projects/{name.upper()}")
    monkeypatch.setattr(
        "app.auth.provider_clients.dropbox.Dropbox",
        lambda **kwargs: kwargs["oauth2_refresh_token"],
    )
    monkeypatch.setattr(
        "app.auth.provider_clients.DropboxStorage", lambda token: storages[token.removesuffix("-refresh")]
    )
    app = create_app()
    with TestClient(app, base_url="https://129.80.227.209") as client:
        assert client.get("/v1/projects").status_code == 401
        for name in ("alice", "bob", "unconnected"):
            token, session = app.state.local_slack_store.create_session("T123", name)
            if name != "unconnected":
                app.state.user_connection_store.save_connection(ProviderConnection(
                    user_id=session.user_id, provider="storage", account_id=name, account_name=name,
                    scopes=("read",), status="connected",
                    refresh_token_encrypted=TokenCipher().encrypt(name + "-refresh", session.user_id),
                ))
            client.cookies.set(SESSION_COOKIE, token)
            response = client.get("/v1/projects")
            if name == "unconnected":
                assert response.status_code == 409
                assert response.json()["error"]["code"] == "provider_not_connected"
            else:
                assert response.json() == {"projects": [name.upper()]}
                assert response.headers["cache-control"] == "no-store"
                credential = client.post("/v1/auth/cli/credentials", headers={
                    "X-CSRF-Token": session.csrf_token,
                }).json()["token"]
                client.cookies.clear()
                assert client.get("/v1/projects", headers={
                    "Authorization": f"Bearer {credential}",
                }).json() == {"projects": [name.upper()]}
    shared.assert_not_called()


@pytest.mark.parametrize(
    "base_url",
    ["http://129.80.227.209", "http://api:8000", "https://example.com", "https://129.80.227.209:8443"],
)
def test_production_auth_requires_configured_https_origin(production_settings, base_url):
    with TestClient(create_app(), base_url=base_url) as client:
        for path in ("/v1/auth/slack/start", "/v1/me", "/v1/whoami", "/v1/workflows/wf_test"):
            assert client.get(path).status_code == 403


def test_untrusted_forwarded_proto_cannot_enable_http(production_settings):
    with TestClient(create_app(), base_url="http://129.80.227.209") as client:
        assert client.get("/v1/me", headers={"X-Forwarded-Proto": "https"}).status_code == 403


@pytest.mark.parametrize("origin", [
    "http://example.com", "https://localhost", "https://127.0.0.1",
    "https://10.0.0.1", "https://example.com:8443", "https://example.com/path",
    "https://example.com?x=1", "https://user@example.com", "https://bad_host.example",
])
def test_invalid_production_origin_is_rejected(production_settings, monkeypatch, origin):
    monkeypatch.setattr(settings, "production_auth_origin", origin)
    with pytest.raises(RuntimeError):
        create_app()


def test_custom_production_hostname_is_used_for_sessions(production_settings, monkeypatch):
    monkeypatch.setattr(settings, "production_auth_origin", "https://service.example.com")
    monkeypatch.setattr(settings, "slack_redirect_uri", "https://service.example.com/v1/auth/slack/callback")
    app = create_app()
    token, session = app.state.local_slack_store.create_session("T123", "alice")
    with TestClient(app, base_url="https://service.example.com") as client:
        client.cookies.set(SESSION_COOKIE, token)
        assert client.get("/v1/me").json()["id"] == session.user_id
    with TestClient(app, base_url="https://129.80.227.209") as client:
        assert client.get("/v1/me").status_code == 403


def test_provider_callbacks_accept_the_configured_hostname(production_settings, monkeypatch):
    for key, value in {
        "production_auth_origin": "https://service.example.com",
        "slack_redirect_uri": "https://service.example.com/v1/auth/slack/callback",
        "production_user_dropbox_oauth": True,
        "dropbox_app_key": "key",
        "dropbox_user_redirect_uri": "https://service.example.com/v1/auth/dropbox/callback",
        "production_user_trello_oauth": True,
        "trello_api_key": "key",
        "trello_app_secret": "secret",
        "trello_user_redirect_uri": "https://service.example.com/v1/auth/trello/callback",
        "production_user_calendar_oauth": True,
        "google_client_id": "google-client", "google_client_secret": "google-secret",
        "google_calendar_redirect_uri": "https://service.example.com/v1/auth/calendar/callback",
    }.items():
        monkeypatch.setattr(settings, key, value)
    app = create_app()
    with TestClient(app, base_url="https://service.example.com") as client:
        assert client.get("/v1/connections/dropbox").status_code == 401
        assert client.get("/v1/connections/trello").status_code == 401
        assert client.get("/v1/connections/calendar").status_code == 401
    with TestClient(app, base_url="https://129.80.227.209") as client:
        assert client.get("/v1/connections/dropbox").status_code == 403
        assert client.get("/v1/connections/trello").status_code == 403
        assert client.get("/v1/connections/calendar").status_code == 403
        assert client.get("/v1/auth/calendar/callback").status_code == 403


@pytest.mark.parametrize("provider", ["dropbox", "trello", "calendar"])
def test_production_provider_flag_requires_matching_callback(production_settings, monkeypatch, provider):
    monkeypatch.setattr(settings, f"production_user_{provider}_oauth", True)
    monkeypatch.setattr(settings, "dropbox_app_key", "key")
    monkeypatch.setattr(settings, "trello_api_key", "key")
    monkeypatch.setattr(settings, "trello_app_secret", "secret")
    monkeypatch.setattr(settings, "google_client_id", "client")
    monkeypatch.setattr(settings, "google_client_secret", "secret")
    setting = {
        "dropbox": "dropbox_user_redirect_uri", "trello": "trello_user_redirect_uri",
        "calendar": "google_calendar_redirect_uri",
    }[provider]
    monkeypatch.setattr(settings, setting, f"https://other.example/v1/auth/{provider}/callback")
    with pytest.raises(RuntimeError):
        create_app()


@pytest.mark.parametrize("provider", ["dropbox", "trello", "calendar"])
def test_production_provider_oauth_is_disabled_by_default(production_settings, provider):
    with TestClient(create_app(), base_url="https://129.80.227.209") as client:
        assert client.get(f"/v1/connections/{provider}").status_code == 404
        assert client.post(f"/v1/connections/{provider}/start").status_code == 404
        assert client.get(f"/v1/auth/{provider}/callback").status_code == 404


@pytest.mark.parametrize("provider", ["dropbox", "trello", "calendar"])
def test_production_provider_oauth_cannot_run_without_production_sessions(
    production_settings, monkeypatch, provider
):
    monkeypatch.setattr(settings, "production_slack_sign_in", False)
    monkeypatch.setattr(settings, f"production_user_{provider}_oauth", True)
    with pytest.raises(RuntimeError, match="requires production Slack"):
        create_app()


@pytest.mark.parametrize("provider", ["dropbox", "trello", "calendar"])
@pytest.mark.parametrize("callback", [
    "http://service.example.com/v1/auth/{provider}/callback",
    "https://service.example.com:8443/v1/auth/{provider}/callback",
    "https://service.example.com/v1/auth/{provider}/callback?x=1",
    "https://service.example.com/v1/auth/{provider}/callback#x",
    "https://evil@service.example.com/v1/auth/{provider}/callback",
    "https://service.example.com/v1/auth/{provider}/other",
])
def test_production_provider_callbacks_reject_unsafe_urls(
    production_settings, monkeypatch, provider, callback
):
    monkeypatch.setattr(settings, "production_auth_origin", "https://service.example.com")
    monkeypatch.setattr(settings, "slack_redirect_uri", "https://service.example.com/v1/auth/slack/callback")
    monkeypatch.setattr(settings, f"production_user_{provider}_oauth", True)
    monkeypatch.setattr(settings, "dropbox_app_key", "key")
    monkeypatch.setattr(settings, "trello_api_key", "key")
    monkeypatch.setattr(settings, "trello_app_secret", "secret")
    monkeypatch.setattr(settings, "google_client_id", "client")
    monkeypatch.setattr(settings, "google_client_secret", "secret")
    setting = {
        "dropbox": "dropbox_user_redirect_uri", "trello": "trello_user_redirect_uri",
        "calendar": "google_calendar_redirect_uri",
    }[provider]
    monkeypatch.setattr(settings, setting, callback.format(provider=provider))
    with pytest.raises(RuntimeError, match="callback"):
        create_app()


@pytest.mark.parametrize("missing", ["google_client_id", "google_client_secret"])
def test_calendar_requires_google_credentials(production_settings, monkeypatch, missing):
    monkeypatch.setattr(settings, "production_auth_origin", "https://syncflow.duckdns.org")
    monkeypatch.setattr(settings, "slack_redirect_uri", "https://syncflow.duckdns.org/v1/auth/slack/callback")
    monkeypatch.setattr(settings, "production_user_calendar_oauth", True)
    monkeypatch.setattr(settings, "google_calendar_redirect_uri", "https://syncflow.duckdns.org/v1/auth/calendar/callback")
    monkeypatch.setattr(settings, "google_client_id", "client")
    monkeypatch.setattr(settings, "google_client_secret", "secret")
    monkeypatch.setattr(settings, missing, None)
    with pytest.raises(RuntimeError, match="credentials"):
        create_app()


def test_calendar_rejects_raw_ip_callback(production_settings, monkeypatch):
    monkeypatch.setattr(settings, "production_user_calendar_oauth", True)
    monkeypatch.setattr(settings, "google_client_id", "client")
    monkeypatch.setattr(settings, "google_client_secret", "secret")
    monkeypatch.setattr(settings, "google_calendar_redirect_uri", "https://129.80.227.209/v1/auth/calendar/callback")
    with pytest.raises(RuntimeError, match="hostname"):
        create_app()


def test_production_calendar_connection_is_user_and_session_bound(production_settings, monkeypatch):
    from app.integrations import google_calendar_oauth

    for key, value in {
        "production_auth_origin": "https://syncflow.duckdns.org",
        "slack_redirect_uri": "https://syncflow.duckdns.org/v1/auth/slack/callback",
        "production_user_calendar_oauth": True, "google_client_id": "client",
        "google_client_secret": "secret",
        "google_calendar_redirect_uri": "https://syncflow.duckdns.org/v1/auth/calendar/callback",
    }.items():
        monkeypatch.setattr(settings, key, value)
    claims = {"sub": "google-user", "email": "alice@example.com", "email_verified": True}
    exchange = Mock(return_value={
        "refresh_token": "private-refresh", "id_token": "signed-id-token",
        "scope": "openid email " + google_calendar_oauth.CALENDAR_SCOPE,
    })
    monkeypatch.setattr(google_calendar_oauth.OAuth2Session, "fetch_token", exchange)
    monkeypatch.setattr(google_calendar_oauth.id_token, "verify_oauth2_token", lambda *args: claims)
    app = create_app()
    token, alice = app.state.local_slack_store.create_session("T123", "alice")
    other_token, _ = app.state.local_slack_store.create_session("T123", "bob")
    second_token, _ = app.state.local_slack_store.create_session("T123", "alice")
    with TestClient(app, base_url="https://syncflow.duckdns.org") as client:
        assert client.get("/v1/connections/calendar").status_code == 401
        client.cookies.set(SESSION_COOKIE, token)
        assert client.post("/v1/connections/calendar/start").status_code == 403
        start = client.post("/v1/connections/calendar/start", headers={"X-CSRF-Token": alice.csrf_token})
        assert start.status_code == 200
        params = parse_qs(urlsplit(start.json()["authorization_url"]).query)
        assert params["redirect_uri"] == ["https://syncflow.duckdns.org/v1/auth/calendar/callback"]
        assert params["code_challenge_method"] == ["S256"]
        claims["nonce"] = params["nonce"][0]
        callback = {"state": params["state"][0], "code": "code"}
        for wrong_token in (other_token, second_token):
            client.cookies.set(SESSION_COOKIE, wrong_token)
            assert client.get("/v1/auth/calendar/callback", params=callback).status_code == 400
        exchange.assert_not_called()
        client.cookies.set(SESSION_COOKIE, token)
        response = client.get("/v1/auth/calendar/callback", params=callback, follow_redirects=False)
        assert response.status_code == 303
        assert client.get("/v1/auth/calendar/callback", params=callback).status_code == 400
        stored = app.state.user_connection_store.get_connection(alice.user_id, "calendar")
        assert stored is not None
        assert "private-refresh" not in stored.refresh_token_encrypted
        assert TokenCipher().decrypt(stored.refresh_token_encrypted, alice.user_id) == "private-refresh"
        client.cookies.set(SESSION_COOKIE, other_token)
        assert client.get("/v1/connections/calendar").json() == {"status": "not_connected"}
    with TestClient(create_app(), base_url="https://syncflow.duckdns.org") as client:
        client.cookies.set(SESSION_COOKIE, token)
        assert client.get("/v1/connections/calendar").json() == {
            "status": "connected", "account_name": "alice@example.com",
        }


def test_production_dropbox_connection_is_user_and_session_bound(production_settings, monkeypatch):
    from app.providers.dropbox import user_oauth
    from app.providers.dropbox.local_oauth import SCOPES

    monkeypatch.setattr(settings, "production_user_dropbox_oauth", True)
    monkeypatch.setattr(settings, "dropbox_app_key", "key")
    monkeypatch.setattr(settings, "dropbox_user_redirect_uri",
                        "https://129.80.227.209/v1/auth/dropbox/callback")
    monkeypatch.setattr(user_oauth.OAuth2Session, "fetch_token", Mock(return_value={
        "refresh_token": "private-token", "account_id": "account", "scope": " ".join(SCOPES),
    }))
    dbx = Mock()
    dbx.users_get_current_account.return_value = SimpleNamespace(
        account_id="account", name=SimpleNamespace(display_name="Dropbox User"),
    )
    monkeypatch.setattr(user_oauth.dropbox, "Dropbox", Mock(return_value=dbx))
    app = create_app()
    token, alice = app.state.local_slack_store.create_session("T123", "alice")
    bob_token, _ = app.state.local_slack_store.create_session("T123", "bob")
    with TestClient(app, base_url="https://129.80.227.209") as client:
        assert client.get("/v1/connections/dropbox").status_code == 401
        client.cookies.set(SESSION_COOKIE, token)
        assert client.post("/v1/connections/dropbox/start").status_code == 403
        start = client.post("/v1/connections/dropbox/start", headers={"X-CSRF-Token": alice.csrf_token})
        assert start.status_code == 200
        state = parse_qs(urlsplit(start.json()["authorization_url"]).query)["state"][0]
        client.cookies.set(SESSION_COOKIE, bob_token)
        assert client.get("/v1/auth/dropbox/callback", params={"state": state, "code": "code"}).status_code == 400
        client.cookies.set(SESSION_COOKIE, token)
        response = client.get("/v1/auth/dropbox/callback", params={"state": state, "code": "code"})
        assert response.status_code == 200
        assert response.url.path == "/v1/connections" and response.url.params["connected"] == "dropbox"
        assert client.get("/v1/connections/dropbox").json() == {"status": "connected", "account_name": "Dropbox User"}
        assert client.get("/v1/auth/dropbox/callback", params={"state": state, "code": "code"}).status_code == 400
        assert "private-token" not in response.text
        client.cookies.set(SESSION_COOKIE, bob_token)
        assert client.get("/v1/connections/dropbox").json()["status"] == "not_connected"
    with TestClient(create_app(), base_url="https://129.80.227.209") as client:
        client.cookies.set(SESSION_COOKIE, token)
        assert client.get("/v1/connections/dropbox").json()["status"] == "connected"


def test_disconnect_with_cli_bearer_is_user_scoped(production_settings, monkeypatch):
    from app.db.models import ProviderConnectionRecord

    monkeypatch.setattr(settings, "production_user_dropbox_oauth", True)
    monkeypatch.setattr(settings, "dropbox_app_key", "key")
    monkeypatch.setattr(
        settings, "dropbox_user_redirect_uri", "https://129.80.227.209/v1/auth/dropbox/callback"
    )
    revoked = Mock()
    monkeypatch.setattr("app.providers.dropbox.user_oauth.revoke_dropbox", revoked)
    app = create_app()
    alice_cookie, alice = app.state.local_slack_store.create_session("T123", "alice")
    _, bob = app.state.local_slack_store.create_session("T123", "bob")
    for user in (alice, bob):
        app.state.user_connection_store.save_connection(ProviderConnection(
            user_id=user.user_id, provider="storage", account_id="account", account_name="Name",
            scopes=("read",), refresh_token_encrypted="encrypted", status="connected",
        ))
    with TestClient(app, base_url="https://129.80.227.209") as client:
        client.cookies.set(SESSION_COOKIE, alice_cookie)
        assert client.post("/v1/connections/dropbox/disconnect").status_code == 403
        token = client.post("/v1/auth/cli/credentials", headers={
            "X-CSRF-Token": alice.csrf_token,
        }).json()["token"]
        response = client.post("/v1/connections/dropbox/disconnect", headers={
            "Authorization": f"Bearer {token}",
        })
        assert response.status_code == 200
        assert response.json() == {"status": "disconnected", "provider_revocation": "confirmed"}
        assert app.state.user_connection_store.get_connection(alice.user_id, "storage") is None
        assert app.state.user_connection_store.get_connection(bob.user_id, "storage") is not None
        assert revoked.call_args.args[0].user_id == alice.user_id
        with production_settings() as db:
            row = db.query(ProviderConnectionRecord).filter_by(
                user_id=alice.user_id, provider="storage"
            ).one()
            assert row.credentials_encrypted == ""
            assert row.status == "disconnected"
    with TestClient(create_app(), base_url="https://129.80.227.209") as client:
        client.cookies.set(SESSION_COOKIE, alice_cookie)
        assert client.get("/v1/connections/dropbox").json()["status"] == "not_connected"


def test_disconnect_waits_for_inflight_calendar_refresh(production_settings, monkeypatch):
    from app.auth.errors import ProviderNotConnected
    from app.auth.database_connection_store import DatabaseConnectionStore

    monkeypatch.setattr(settings, "google_client_id", "client")
    monkeypatch.setattr(settings, "google_client_secret", "secret")
    app = create_app()
    _, alice = app.state.local_slack_store.create_session("T123", "alice")
    store = DatabaseConnectionStore(production_settings)
    store.save_connection(ProviderConnection(
        user_id=alice.user_id, provider="calendar", account_id="account", account_name="Name",
        scopes=("calendar",),
        refresh_token_encrypted=TokenCipher().encrypt("refresh", alice.user_id),
        status="connected",
    ))
    started = threading.Event()
    release = threading.Event()
    finished = threading.Event()

    def refresh(*args, **kwargs):
        started.set()
        assert release.wait(5)
        return Mock(status_code=200, json=lambda: {"access_token": "access"})

    def disconnect():
        try:
            return store.begin_disconnect(alice.user_id, "calendar", local_only=True)
        finally:
            finished.set()

    monkeypatch.setattr("app.auth.database_connection_store.requests.post", refresh)
    with ThreadPoolExecutor(max_workers=2) as pool:
        refreshing = pool.submit(store.refresh_calendar_access, alice.user_id)
        assert started.wait(5)
        disconnecting = pool.submit(disconnect)
        try:
            assert not finished.wait(0.2)
        finally:
            release.set()
        assert refreshing.result(timeout=5) == "access"
        assert disconnecting.result(timeout=5)[0] == "disconnected"
    with pytest.raises(ProviderNotConnected):
        store.refresh_calendar_access(alice.user_id)


def test_revocation_failure_survives_restart_and_serializes_retry(production_settings):
    from app.auth.database_connection_store import DatabaseConnectionStore
    from app.auth.provider_disconnect import RevocationFailed
    from app.db.models import ProviderConnectionRecord

    app = create_app()
    _, alice = app.state.local_slack_store.create_session("T123", "alice")
    store = DatabaseConnectionStore(production_settings)
    store.save_connection(ProviderConnection(
        user_id=alice.user_id, provider="storage", account_id="account", account_name="Name",
        scopes=("read",), refresh_token_encrypted="encrypted-secret", status="connected",
    ))
    status, generation = store.begin_disconnect(alice.user_id, "storage", False)
    assert status == "revocation_pending"

    def fail(_):
        raise RevocationFailed()

    with pytest.raises(RevocationFailed):
        store.retry_revocation(alice.user_id, "storage", generation, fail)
    store = DatabaseConnectionStore(production_settings)
    assert store.revocation_pending(alice.user_id, "storage")
    with production_settings() as db:
        row = db.query(ProviderConnectionRecord).filter_by(
            user_id=alice.user_id, provider="storage"
        ).one()
        assert row.credentials_encrypted == "encrypted-secret"
        assert row.revoked_at is not None

    started, release = threading.Event(), threading.Event()
    calls = []

    def revoke(connection):
        calls.append(connection)
        started.set()
        assert release.wait(5)

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(store.retry_revocation, alice.user_id, "storage", generation, revoke)
        assert started.wait(5)
        second = pool.submit(store.retry_revocation, alice.user_id, "storage", generation, revoke)
        try:
            assert not second.done()
        finally:
            release.set()
        first.result(timeout=5)
        second.result(timeout=5)
    assert len(calls) == 1
    with production_settings() as db:
        row = db.query(ProviderConnectionRecord).filter_by(
            user_id=alice.user_id, provider="storage"
        ).one()
        assert row.credentials_encrypted == ""
        assert row.status == "disconnected"


@pytest.mark.parametrize("provider", ["storage", "calendar", "issues"])
def test_disconnect_rejects_consumed_callback_and_inflight_start(production_settings, provider):
    from app.auth.connection_store import OAuthTransaction
    from app.auth.database_connection_store import DatabaseConnectionStore
    from app.auth.errors import ProviderTransactionInvalidated

    app = create_app()
    cookie, alice = app.state.local_slack_store.create_session("T123", "alice")
    store = DatabaseConnectionStore(production_settings)
    state = OAuthTransaction(
        state_hash="a" * 64, user_id=alice.user_id, provider=provider,
        session_hash=hash_state(cookie), verifier_encrypted="encrypted",
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
    )
    generation = store.lifecycle_generation(alice.user_id, provider)
    store.create_transaction(state, generation)
    consumed = store.consume_transaction(
        state.state_hash, provider, alice.user_id, state.session_hash, datetime.now(UTC)
    )
    assert consumed is not None
    assert store.begin_disconnect(alice.user_id, provider, provider == "calendar")[0] == "not_connected"
    conn = ProviderConnection(
        user_id=alice.user_id, provider=provider, account_id="account", account_name="Name",
        scopes=("read",), refresh_token_encrypted="encrypted", status="connected",
    )
    assert not store.save_connection_from_transaction(conn, consumed)
    with pytest.raises(ProviderTransactionInvalidated):
        store.create_transaction(state, generation)
    assert store.get_connection(alice.user_id, provider) is None


def test_production_trello_connection_is_user_and_session_bound(production_settings, monkeypatch):
    from app.integrations import trello_oauth

    monkeypatch.setattr(settings, "production_user_trello_oauth", True)
    monkeypatch.setattr(settings, "trello_api_key", "key")
    monkeypatch.setattr(settings, "trello_app_secret", "secret")
    monkeypatch.setattr(settings, "trello_user_redirect_uri",
                        "https://129.80.227.209/v1/auth/trello/callback")
    monkeypatch.setattr(trello_oauth.OAuth1Session, "fetch_request_token", Mock(return_value={
        "oauth_token": "temporary", "oauth_token_secret": "temporary-secret", "oauth_callback_confirmed": "true",
    }))
    monkeypatch.setattr(trello_oauth.OAuth1Session, "fetch_access_token", Mock(return_value={
        "oauth_token": "private-token", "oauth_token_secret": "private-secret",
    }))
    upstream = requests.Response()
    upstream.status_code = 200
    upstream._content = json.dumps({"id": "account", "fullName": "Trello User"}).encode()
    monkeypatch.setattr(trello_oauth.OAuth1Session, "get", Mock(return_value=upstream))
    app = create_app()
    token, alice = app.state.local_slack_store.create_session("T123", "alice")
    bob_token, _ = app.state.local_slack_store.create_session("T123", "bob")
    with TestClient(app, base_url="https://129.80.227.209") as client:
        assert client.get("/v1/connections/trello").status_code == 401
        client.cookies.set(SESSION_COOKIE, token)
        assert client.post("/v1/connections/trello/start").status_code == 403
        start = client.post("/v1/connections/trello/start", headers={"X-CSRF-Token": alice.csrf_token})
        assert start.status_code == 200
        params = {"oauth_token": "temporary", "oauth_verifier": "verifier"}
        client.cookies.set(SESSION_COOKIE, bob_token)
        assert client.get("/v1/auth/trello/callback", params=params).status_code == 400
        client.cookies.set(SESSION_COOKIE, token)
        response = client.get("/v1/auth/trello/callback", params=params)
        assert response.url.path == "/v1/connections" and response.url.params["connected"] == "trello"
        assert client.get("/v1/connections/trello").json() == {"status": "connected", "account_name": "Trello User"}
        assert "private-token" not in response.text
        assert client.get("/v1/auth/trello/callback", params=params).status_code == 400
        client.cookies.set(SESSION_COOKIE, bob_token)
        assert client.get("/v1/connections/trello").json()["status"] == "not_connected"
    with TestClient(create_app(), base_url="https://129.80.227.209") as client:
        client.cookies.set(SESSION_COOKIE, token)
        assert client.get("/v1/connections/trello").json()["status"] == "connected"


def test_production_rejects_unlisted_workspace(production_settings, monkeypatch):
    app = create_app()

    async def exchange(request, leeway):
        return {"userinfo": {TEAM_CLAIM: "T999", USER_CLAIM: "alice", "sub": "alice"}}

    monkeypatch.setattr(app.state.slack_oauth, "authorize_access_token", exchange)
    state = app.state.local_slack_store.start_transaction()
    with TestClient(app, base_url="https://129.80.227.209") as client:
        assert client.get(
            "/v1/auth/slack/callback", params={"state": state, "code": "code"},
            follow_redirects=False,
        ).status_code == 403
        assert client.cookies.get(SESSION_COOKIE) is None
        assert client.get("/v1/whoami").status_code == 401


def test_production_workflow_never_calls_shared_provider_factories(production_settings, monkeypatch):
    seen = []
    monkeypatch.setattr(settings, "google_client_id", "client")
    monkeypatch.setattr(settings, "google_client_secret", "secret")

    def user_storage(store, user_id):
        seen.append(user_id)
        return FakeDocumentStorage()

    def forbidden():
        raise AssertionError("Shared provider must not be used in production")

    monkeypatch.setattr("app.auth.provider_clients.user_dropbox_storage", user_storage)
    monkeypatch.setattr("app.api.routes.v1_workflows.get_document_storage", forbidden)
    monkeypatch.setattr("app.api.routes.v1_workflows.get_calendar_service", forbidden)
    monkeypatch.setattr("app.api.routes.v1_workflows.get_issue_provider", forbidden)
    app = create_app()
    token, session = app.state.local_slack_store.create_session("T123", "alice")
    with TestClient(app, base_url="https://129.80.227.209") as client:
        client.cookies.set(SESSION_COOKIE, token)
        response = client.post(
            "/v1/workflows",
            headers={"X-CSRF-Token": session.csrf_token},
            json={
                "scenario": "review_readiness",
                "inputs": {"project_key": "atlas", "trello_list_id": "a" * 24},
                "idempotency_key": "test-key",
            },
        )
    assert response.status_code == 201
    assert seen == [session.user_id]
    steps = {step["name"]: step for step in response.json()["steps"]}
    assert steps["read_storage"]["status"] == "completed"
    assert steps["read_calendar"]["error"]["code"] == "provider_not_connected"
    assert steps["read_issues"]["error"]["code"] == "provider_not_connected"


def test_production_workflow_reads_and_approved_writes_use_each_users_dropbox(
    production_settings, monkeypatch
):
    from app.integrations.calendar import InMemoryCalendarService, _MappedCalendarService

    monkeypatch.setattr(settings, "dropbox_app_key", "app-key")
    shared = Mock(side_effect=AssertionError("Shared Dropbox must not be used"))
    monkeypatch.setattr("app.api.routes.v1_workflows.get_document_storage", shared)
    monkeypatch.setattr(
        "app.integrations.user_calendar.UserGoogleCalendar",
        lambda store, user_id: _MappedCalendarService(InMemoryCalendarService()),
    )
    monkeypatch.setattr(
        "app.integrations.user_trello.UserTrelloList",
        lambda store, user_id, list_id: SimpleNamespace(list_issues=lambda **kwargs: []),
    )
    storages = {name: FakeDocumentStorage() for name in ("alice", "bob")}
    for name, storage in storages.items():
        storage.upload("/projects/ATLAS/notes/note.md", f"{name} note".encode())
    dropbox_client = Mock(side_effect=lambda **kwargs: kwargs["oauth2_refresh_token"])
    monkeypatch.setattr("app.auth.provider_clients.dropbox.Dropbox", dropbox_client)
    monkeypatch.setattr(
        "app.auth.provider_clients.DropboxStorage",
        lambda token: storages[token.removesuffix("-refresh")],
    )
    app = create_app()
    with TestClient(app, base_url="https://129.80.227.209") as client:
        for name in ("alice", "bob", "unconnected"):
            token, session = app.state.local_slack_store.create_session("T123", name)
            if name != "unconnected":
                app.state.user_connection_store.save_connection(ProviderConnection(
                    user_id=session.user_id, provider="storage", account_id=name,
                    account_name=name, scopes=("read", "write"),
                    refresh_token_encrypted=TokenCipher().encrypt(name + "-refresh", session.user_id),
                    status="connected",
                ))
            client.cookies.set(SESSION_COOKIE, token)
            headers = {"X-CSRF-Token": session.csrf_token}
            response = client.post("/v1/workflows", headers=headers, json={
                "scenario": "prepare_project_review", "idempotency_key": "review",
                "inputs": {
                    "project_key": "atlas", "review_date": "2026-12-04",
                    "trello_list_id": "a" * 24,
                },
            })
            assert response.status_code == 201
            workflow = response.json()
            if name == "unconnected":
                assert workflow["status"] == "failed"
                assert workflow["steps"][0]["error"]["code"] == "provider_not_connected"
                continue
            assert workflow["status"] == "awaiting_approval"
            proposal = client.get(f"/v1/proposals/{workflow['proposal_id']}").json()
            content = proposal["payload"]["actions"][0]["content"]
            assert f"{name} note" in content
            assert ("bob note" if name == "alice" else "alice note") not in content
            decision = client.post(
                f"/v1/proposals/{proposal['proposal_id']}/decision", headers=headers,
                json={
                    "decision": "approve", "proposal_version": proposal["version"],
                    "proposal_hash": proposal["proposal_hash"],
                },
            )
            assert decision.status_code == 200
            assert decision.json()["status"] == "verified_completed"
            assert storages[name].download("/projects/ATLAS/reviews/2026-12-04.md").decode() == content
    assert [call.kwargs["oauth2_refresh_token"] for call in dropbox_client.call_args_list] == [
        "alice-refresh", "alice-refresh", "bob-refresh", "bob-refresh",
    ]
    shared.assert_not_called()


def test_production_workflow_uses_session_users_trello_and_selected_list(production_settings, monkeypatch):
    monkeypatch.setattr(settings, "trello_api_key", "app-key")
    monkeypatch.setattr(settings, "trello_app_secret", "app-secret")
    app = create_app()
    alice_token, alice = app.state.local_slack_store.create_session("T123", "alice")
    bob_token, bob = app.state.local_slack_store.create_session("T123", "bob")
    for session, value in ((alice, "alice"), (bob, "bob")):
        payload = json.dumps({
            "token": value + "-token", "token_secret": value + "-secret",
            "expires_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
        })
        app.state.user_connection_store.save_connection(ProviderConnection(
            user_id=session.user_id, provider="issues", account_id=value,
            account_name=value, scopes=("read",),
            refresh_token_encrypted=TokenCipher().encrypt(payload, session.user_id),
            status="connected",
        ))
    seen = []

    def team4_urlopen(request, timeout=None):
        # Team 4's implementation sends the user's token in the header, never in the URL.
        token = request.get_header("Authorization").split('oauth_token="')[1].rstrip('"')
        seen.append((token, request.full_url.split("?")[0]))
        return io.BytesIO(json.dumps([{"id": "5" * 24, "name": "[ATLAS] Task"}]).encode())

    monkeypatch.setattr("team_4_issue_tracker_trello.provider.urlopen", team4_urlopen)
    with TestClient(app, base_url="https://129.80.227.209") as client:
        for token, session, list_id in ((alice_token, alice, "a" * 24), (bob_token, bob, "b" * 24)):
            client.cookies.set(SESSION_COOKIE, token)
            response = client.post(
                "/v1/workflows",
                headers={"X-CSRF-Token": session.csrf_token},
                json={
                    "scenario": "review_readiness", "idempotency_key": "test-key",
                    "inputs": {"project_key": "atlas", "trello_list_id": list_id},
                },
            )
            assert response.status_code == 201
            assert response.json()["result"]["open_issues"] == 1
    assert seen == [
        ("alice-token", "https://api.trello.com/1/lists/" + "a" * 24 + "/cards"),
        ("bob-token", "https://api.trello.com/1/lists/" + "b" * 24 + "/cards"),
    ]


def test_production_workflow_requires_explicit_trello_list(production_settings):
    app = create_app()
    token, session = app.state.local_slack_store.create_session("T123", "alice")
    with TestClient(app, base_url="https://129.80.227.209") as client:
        client.cookies.set(SESSION_COOKIE, token)
        response = client.post(
            "/v1/workflows",
            headers={"X-CSRF-Token": session.csrf_token},
            json={
                "scenario": "review_readiness",
                "idempotency_key": "test-key",
                "inputs": {"project_key": "atlas"},
            },
        )
        assert response.status_code == 400
        assert response.json()["error"]["code"] == "invalid_request"


def test_trello_picker_is_scoped_to_session_user(production_settings, monkeypatch):
    monkeypatch.setattr(settings, "trello_api_key", "app-key")
    monkeypatch.setattr(settings, "trello_app_secret", "app-secret")
    app = create_app()
    alice_token, alice = app.state.local_slack_store.create_session("T123", "alice")
    bob_token, bob = app.state.local_slack_store.create_session("T123", "bob")
    alice_cli, _ = app.state.local_slack_store.create_cli_credential(alice_token, alice.user_id)
    for session, value in ((alice, "alice"), (bob, "bob")):
        payload = json.dumps({
            "token": value + "-token", "token_secret": value + "-secret",
            "expires_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
        })
        app.state.user_connection_store.save_connection(ProviderConnection(
            user_id=session.user_id, provider="issues", account_id=value,
            account_name=value, scopes=("read",),
            refresh_token_encrypted=TokenCipher().encrypt(payload, session.user_id),
            status="connected",
        ))
    seen = []

    def oauth(**kwargs):
        token = kwargs["resource_owner_key"]
        seen.append(token)
        upstream = requests.Response()
        upstream.status_code = 200
        upstream.raw = BytesIO(json.dumps([{
            "name": token,
            "lists": [{"id": ("a" if token == "alice-token" else "b") * 24,
                       "name": "<script>unsafe</script>"}],
        }]).encode())
        client = Mock()
        client.get.return_value = upstream
        return client

    monkeypatch.setattr("app.integrations.user_trello.OAuth1Session", oauth)
    with TestClient(app, base_url="https://129.80.227.209") as client:
        assert client.get("/v1/connections/trello/lists").status_code == 401
        assert client.get("/v1/trello-picker").status_code == 401
        for token, name, list_id in (
            (alice_token, "alice", "a" * 24), (bob_token, "bob", "b" * 24),
        ):
            client.cookies.set(SESSION_COOKIE, token)
            response = client.get("/v1/connections/trello/lists")
            assert response.json() == {"lists": [{
                "id": list_id, "name": "<script>unsafe</script>", "board": name + "-token",
            }]}
            assert response.headers["cache-control"] == "no-store"
        page = client.get("/v1/trello-picker")
        assert page.status_code == 200
        assert "textContent" in page.text
        assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
        response = client.get(
            "/v1/connections/trello/lists", headers={"Authorization": f"Bearer {alice_cli}"}
        )
        assert response.status_code == 200
        assert response.json()["lists"][0]["id"] == "a" * 24
        assert client.get(
            "/v1/connections/trello/lists", headers={"Authorization": "Bearer invalid"}
        ).status_code == 401
        app.state.local_slack_store.revoke_cli_credential(alice_cli)
        assert client.get(
            "/v1/connections/trello/lists", headers={"Authorization": f"Bearer {alice_cli}"}
        ).status_code == 401
    assert seen == ["alice-token", "bob-token", "alice-token"]


def test_trello_discovery_bearer_without_connection_does_not_call_provider(
    production_settings, monkeypatch
):
    app = create_app()
    cookie, session = app.state.local_slack_store.create_session("T123", "unconnected")
    token, _ = app.state.local_slack_store.create_cli_credential(cookie, session.user_id)
    provider = Mock()
    monkeypatch.setattr("app.integrations.user_trello.OAuth1Session", provider)
    with TestClient(app, base_url="https://129.80.227.209") as client:
        response = client.get(
            "/v1/connections/trello/lists", headers={"Authorization": f"Bearer {token}"}
        )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "provider_not_connected"
    provider.assert_not_called()


def test_trello_picker_rejects_invalid_and_oversized_provider_data(production_settings, monkeypatch):
    from app.integrations.trello_picker import MAX_RESPONSE_BYTES

    app = create_app()
    token, _ = app.state.local_slack_store.create_session("T123", "alice")
    upstream = requests.Response()
    upstream.status_code = 200
    upstream.raw = BytesIO(b'{"bad":"shape"}')
    oauth = Mock()
    oauth.get.return_value = upstream
    monkeypatch.setattr("app.integrations.trello_picker.user_trello_client", lambda *_: oauth)
    with TestClient(app, base_url="https://129.80.227.209") as client:
        client.cookies.set(SESSION_COOKIE, token)
        assert client.get("/v1/connections/trello/lists").status_code == 502
        upstream = requests.Response()
        upstream.status_code = 200
        upstream.raw = BytesIO(b"x" * (MAX_RESPONSE_BYTES + 1))
        oauth.get.return_value = upstream
        assert client.get("/v1/connections/trello/lists").status_code == 502
    assert oauth.close.call_count == 2


def test_production_provider_save_rechecks_session(production_settings):
    app = create_app()
    token, session = app.state.local_slack_store.create_session("T123", "alice")
    request = Request({
        "type": "http", "method": "GET", "path": "/", "app": app,
        "headers": [(b"cookie", f"{SESSION_COOKIE}={token}".encode())],
    })
    connection = ProviderConnection(
        user_id=session.user_id, provider="issues", account_id="account",
        account_name="Account", scopes=("read",),
        refresh_token_encrypted="encrypted", status="connected",
    )
    save_provider_connection(request, connection)
    app.state.local_slack_store.revoke_session(token)
    with pytest.raises(Unauthenticated):
        save_provider_connection(request, connection)
