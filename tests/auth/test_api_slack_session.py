from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, update
from sqlalchemy.orm import sessionmaker

from app.api.routes import v1_workflows
from app.auth.connection_store import ProviderConnection
from app.auth.crypto import TokenCipher, hash_state
from app.auth.slack import SESSION_COOKIE, TEAM_CLAIM, USER_CLAIM
from app.core.config import settings
from app.db.models import AuthSession, Base, Proposal, Workflow
from app.integrations.calendar import InMemoryCalendarService, _MappedCalendarService
from app.integrations.issue_tracker import InMemoryIssueProvider, _MappedIssueProvider
from app.main import create_app
from tests.fakes import FakeDocumentStorage


@pytest.fixture
def session_app(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'auth.db'}")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine, expire_on_commit=False)
    values = {
        "auth_mode": "session", "env": "development", "local_slack_sign_in": True,
        "local_auth_database": True, "local_dropbox_oauth": False,
        "local_user_dropbox_oauth": True, "local_user_calendar_oauth": True,
        "local_user_trello_oauth": True, "slack_client_id": "client",
        "slack_client_secret": "secret", "slack_session_secret": "s" * 40,
        "slack_allowed_workspace_ids": "team",
        "slack_redirect_uri": "https://localhost:8000/v1/auth/slack/callback",
        "dropbox_app_key": "key",
        "dropbox_user_redirect_uri": "https://localhost:8000/v1/auth/dropbox/callback",
        "google_client_id": "client", "google_client_secret": "secret",
        "google_calendar_redirect_uri": "https://localhost:8000/v1/auth/calendar/callback",
        "trello_api_key": "key", "trello_app_secret": "secret",
        "trello_user_redirect_uri": "https://localhost:8000/v1/auth/trello/callback",
        "token_encryption_key": Fernet.generate_key().decode(),
    }
    for key, value in values.items():
        monkeypatch.setattr(settings, key, value)
    monkeypatch.setattr("app.db.session.get_sessionmaker", lambda: sessions)
    app = create_app()
    with TestClient(app, base_url="https://localhost:8000", client=("127.0.0.1", 1)) as client:
        yield app, client, sessions
    engine.dispose()


def test_selected_routes_require_session_and_logout_revokes_it(session_app):
    app, client, _ = session_app
    endpoints = [
        ("GET", "/v1/me"), ("GET", "/v1/whoami"),
        ("GET", "/v1/connections/dropbox"), ("GET", "/v1/connections/calendar"),
        ("GET", "/v1/connections/trello"), ("GET", "/v1/workflows/missing"),
        ("GET", "/v1/proposals/missing"), ("POST", "/v1/auth/logout"),
        ("POST", "/v1/workflows"), ("POST", "/v1/workflows/missing/cancel"),
        ("POST", "/v1/proposals/missing/decision"),
    ]
    for method, path in endpoints:
        assert client.request(method, path).status_code == 401
    assert client.get("/v1/whoami", headers={"Authorization": "Bearer dev:alice"}).status_code == 401

    token, session = app.state.local_slack_store.create_session("team", "alice")
    client.cookies.set(SESSION_COOKIE, token)
    assert client.get("/v1/me").json()["id"] == session.user_id
    assert client.get("/v1/whoami").json() == {"id": session.user_id}
    for provider in ("dropbox", "calendar", "trello"):
        assert client.get(f"/v1/connections/{provider}").json()["status"] == "not_connected"
    assert client.post("/v1/auth/logout").status_code == 403
    assert client.post("/v1/auth/logout", headers={"X-CSRF-Token": session.csrf_token}).status_code == 204
    client.cookies.set(SESSION_COOKIE, token)
    for method, path in endpoints:
        assert client.request(method, path).status_code == 401


def test_cookie_writes_require_csrf_and_records_are_user_scoped(session_app):
    app, client, sessions = session_app
    token, alice = app.state.local_slack_store.create_session("team", "alice")
    bob_token, _ = app.state.local_slack_store.create_session("team", "bob")
    with sessions.begin() as db:
        db.add(Workflow(
            id="wf_alice", user_id=alice.user_id, scenario="review_readiness",
            inputs={}, idempotency_key="key", request_digest="digest", status="completed",
        ))
        db.add(Proposal(
            id="pr_alice", user_id=alice.user_id, action="review", payload={},
            payload_hash="a" * 64, status="pending", expires_at=datetime.now(UTC) + timedelta(days=1),
        ))

    client.cookies.set(SESSION_COOKIE, token)
    assert client.get("/v1/workflows/wf_alice").status_code == 200
    assert client.get("/v1/proposals/pr_alice").status_code == 200
    workflow = {"scenario": "review_readiness", "inputs": {}, "idempotency_key": "x"}
    decision = {"decision": "reject", "proposal_version": 1, "proposal_hash": "a" * 64}
    for path, body in (
        ("/v1/workflows", workflow),
        ("/v1/workflows/wf_alice/cancel", None),
        ("/v1/proposals/pr_alice/decision", decision),
    ):
        assert client.post(path, json=body).status_code == 403
        assert client.post(path, json=body, headers={"X-CSRF-Token": "wrong"}).status_code == 403
    assert client.post(
        "/v1/workflows/missing/cancel", headers={"X-CSRF-Token": alice.csrf_token}
    ).status_code == 404

    client.cookies.set(SESSION_COOKIE, bob_token)
    assert client.get("/v1/workflows/wf_alice").status_code == 404
    assert client.get("/v1/proposals/pr_alice").status_code == 404


def test_expired_session_is_rejected(session_app):
    app, client, sessions = session_app
    token, _ = app.state.local_slack_store.create_session("team", "alice")
    with sessions.begin() as db:
        db.execute(update(AuthSession).where(AuthSession.token_hash == hash_state(token)).values(
            expires_at=datetime.now(UTC) - timedelta(seconds=1)
        ))
    client.cookies.set(SESSION_COOKIE, token)
    assert client.get("/v1/whoami").status_code == 401
    assert client.get("/v1/workflows/missing").status_code == 401


def test_session_can_create_workflow_with_csrf(session_app):
    app, client, sessions = session_app
    app.dependency_overrides[v1_workflows.storage_factory] = lambda: FakeDocumentStorage
    app.dependency_overrides[v1_workflows.calendar_factory] = (
        lambda: lambda: _MappedCalendarService(InMemoryCalendarService())
    )
    app.dependency_overrides[v1_workflows.issues_factory] = (
        lambda: lambda: _MappedIssueProvider(InMemoryIssueProvider())
    )
    token, alice = app.state.local_slack_store.create_session("team", "alice")
    client.cookies.set(SESSION_COOKIE, token)
    response = client.post(
        "/v1/workflows",
        headers={"X-CSRF-Token": alice.csrf_token},
        json={"scenario": "review_readiness", "inputs": {"project_key": "atlas"}, "idempotency_key": "k"},
    )
    assert response.status_code == 201
    with sessions() as db:
        workflow = db.get(Workflow, response.json()["workflow_id"])
        assert workflow is not None
        assert workflow.user_id == alice.user_id


def test_local_selected_trello_list_never_uses_shared_issue_provider(session_app):
    app, client, _ = session_app
    app.dependency_overrides[v1_workflows.storage_factory] = lambda: FakeDocumentStorage
    app.dependency_overrides[v1_workflows.calendar_factory] = (
        lambda: lambda: _MappedCalendarService(InMemoryCalendarService())
    )

    def forbidden():
        raise AssertionError("Shared issue provider must not be used")

    app.dependency_overrides[v1_workflows.issues_factory] = lambda: forbidden
    token, alice = app.state.local_slack_store.create_session("team", "alice")
    client.cookies.set(SESSION_COOKIE, token)
    response = client.post(
        "/v1/workflows",
        headers={"X-CSRF-Token": alice.csrf_token},
        json={"scenario": "review_readiness", "idempotency_key": "list-test",
              "inputs": {"project_key": "atlas", "trello_list_id": "a" * 24}},
    )
    assert response.status_code == 201
    steps = {step["name"]: step for step in response.json()["steps"]}
    assert steps["read_issues"]["error"]["code"] == "provider_not_connected"


def test_local_picker_reads_each_users_dropbox_without_shared_fallback(session_app, monkeypatch):
    app, client, _ = session_app
    app.dependency_overrides[v1_workflows.calendar_factory] = (
        lambda: lambda: _MappedCalendarService(InMemoryCalendarService())
    )
    shared = Mock(side_effect=AssertionError("Shared Dropbox must not be used"))
    app.dependency_overrides[v1_workflows.storage_factory] = lambda: shared
    dropbox_client = Mock()
    monkeypatch.setattr("app.auth.provider_clients.dropbox.Dropbox", dropbox_client)
    monkeypatch.setattr("app.auth.provider_clients.DropboxStorage", lambda _: FakeDocumentStorage())
    for name in ("alice", "bob", "unconnected"):
        token, session = app.state.local_slack_store.create_session("team", name)
        if name != "unconnected":
            app.state.user_connection_store.save_connection(ProviderConnection(
                user_id=session.user_id, provider="storage", account_id=name,
                account_name=name, scopes=("read",),
                refresh_token_encrypted=TokenCipher().encrypt(name + "-refresh", session.user_id),
                status="connected",
            ))
        client.cookies.set(SESSION_COOKIE, token)
        response = client.post(
            "/v1/workflows",
            headers={"X-CSRF-Token": session.csrf_token},
            json={"scenario": "review_readiness", "idempotency_key": "list-test",
                  "inputs": {"project_key": "atlas", "trello_list_id": "a" * 24}},
        )
        assert response.status_code == 201
        step = next(s for s in response.json()["steps"] if s["name"] == "read_storage")
        if name == "unconnected":
            assert step["status"] == "failed"
            assert step["error"]["code"] == "provider_not_connected"
        else:
            assert step["status"] == "completed"
    assert [call.kwargs["oauth2_refresh_token"] for call in dropbox_client.call_args_list] == [
        "alice-refresh", "bob-refresh",
    ]
    shared.assert_not_called()


def test_allowlist_is_required_at_startup(session_app, monkeypatch):
    monkeypatch.setattr(settings, "slack_allowed_workspace_ids", " , ")
    with pytest.raises(RuntimeError, match="allowed workspace"):
        create_app()


@pytest.mark.parametrize("team,expected", [("team", 303), ("other", 403)])
def test_verified_workspace_is_checked_before_creating_session(session_app, monkeypatch, team, expected):
    app, client, sessions = session_app

    async def exchange(request, leeway):
        return {"userinfo": {TEAM_CLAIM: team, USER_CLAIM: "alice", "sub": "alice"}}

    monkeypatch.setattr(app.state.slack_oauth, "authorize_access_token", exchange)
    state = app.state.local_slack_store.start_transaction()
    response = client.get(
        "/v1/auth/slack/callback", params={"state": state, "code": "code"},
        follow_redirects=False,
    )
    assert response.status_code == expected
    with sessions() as db:
        assert (db.query(AuthSession).count() == 1) == (expected == 303)
    assert (client.cookies.get(SESSION_COOKIE) is not None) == (expected == 303)


def test_removed_workspace_cannot_use_existing_session(session_app, monkeypatch):
    app, client, _ = session_app
    token, _ = app.state.local_slack_store.create_session("team", "alice")
    client.cookies.set(SESSION_COOKIE, token)
    assert client.get("/v1/whoami").status_code == 200
    monkeypatch.setattr(settings, "slack_allowed_workspace_ids", "another-team")
    new_app = create_app()
    with TestClient(new_app, base_url="https://localhost:8000", client=("127.0.0.1", 1)) as new_client:
        new_client.cookies.set(SESSION_COOKIE, token)
        assert new_client.get("/v1/me").status_code == 401
        assert new_client.get("/v1/whoami").status_code == 401
        assert new_client.get("/v1/connections/dropbox").status_code == 401
