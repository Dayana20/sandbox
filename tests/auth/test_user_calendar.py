import os
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

import pytest
from calendar_contract import CreateEvent
from cryptography.fernet import Fernet
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.auth.connection_store import ProviderConnection
from app.auth.crypto import TokenCipher
from app.auth.database_connection_store import DatabaseConnectionStore
from app.auth.errors import ProviderNotConnected, ProviderReauthRequired
from app.core.config import settings
from app.db.models import Base, User
from app.integrations.user_calendar import UserGoogleCalendar
from app.errors import ProviderError


@pytest.fixture
def store(tmp_path, monkeypatch):
    test_url = os.getenv("AUTH_TEST_DATABASE_URL")
    if test_url:
        schema = "calendar_test_" + uuid.uuid4().hex
        admin = create_engine(test_url)
        with admin.begin() as db:
            db.execute(text(f'CREATE SCHEMA "{schema}"'))
        engine = create_engine(test_url, connect_args={"options": f"-csearch_path={schema}"})
    else:
        schema = None
        engine = create_engine(f"sqlite:///{tmp_path / 'calendar.db'}")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(settings, "token_encryption_key", Fernet.generate_key().decode())
    monkeypatch.setattr(settings, "google_client_id", "client")
    monkeypatch.setattr(settings, "google_client_secret", "secret")
    with sessions.begin() as db:
        db.add_all([User(id="alice"), User(id="bob")])
    yield DatabaseConnectionStore(sessions)
    engine.dispose()
    if schema is not None:
        with admin.begin() as db:
            db.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin.dispose()


def save(store, user, refresh):
    store.save_connection(ProviderConnection(
        user_id=user, provider="calendar", account_id=user, account_name=user,
        scopes=("calendar",), refresh_token_encrypted=TokenCipher().encrypt(refresh, user),
        status="connected",
    ))


def test_refresh_is_user_scoped_and_persists_rotated_refresh_token(store, monkeypatch):
    save(store, "alice", "alice-refresh")
    save(store, "bob", "bob-refresh")
    post = Mock(side_effect=[
        Mock(status_code=200, json=lambda: {
            "access_token": "alice-access", "refresh_token": "alice-new-refresh",
        }),
        Mock(status_code=200, json=lambda: {"access_token": "bob-access"}),
    ])
    monkeypatch.setattr("app.auth.database_connection_store.requests.post", post)
    assert store.refresh_calendar_access("alice") == "alice-access"
    assert store.refresh_calendar_access("bob") == "bob-access"
    assert [call.kwargs["data"]["refresh_token"] for call in post.call_args_list] == [
        "alice-refresh", "bob-refresh",
    ]
    assert TokenCipher().decrypt(store.get_connection("alice", "calendar").refresh_token_encrypted, "alice") == "alice-new-refresh"
    assert TokenCipher().decrypt(store.get_connection("bob", "calendar").refresh_token_encrypted, "bob") == "bob-refresh"


def test_missing_or_revoked_token_never_falls_back_to_shared_account(store, monkeypatch):
    post = Mock(return_value=Mock(status_code=400, json=lambda: {"error": "invalid_grant"}))
    monkeypatch.setattr("app.auth.database_connection_store.requests.post", post)
    with pytest.raises(ProviderNotConnected):
        store.refresh_calendar_access("alice")
    post.assert_not_called()
    save(store, "alice", "expired")
    with pytest.raises(ProviderReauthRequired):
        store.refresh_calendar_access("alice")
    assert store.get_connection("alice", "calendar").status == "reauth_required"
    with pytest.raises(ProviderReauthRequired):
        store.refresh_calendar_access("alice")
    assert post.call_count == 1


def test_calendar_reads_with_users_refreshed_token(store, monkeypatch):
    save(store, "alice", "alice-refresh")
    monkeypatch.setattr(
        "app.auth.database_connection_store.requests.post",
        Mock(return_value=Mock(status_code=200, json=lambda: {"access_token": "alice-access"})),
    )
    request = Mock(return_value=Mock(status_code=200, json=lambda: {
        "id": "event", "summary": "Meeting",
        "start": {"dateTime": "2026-12-04T15:00:00-05:00"},
        "end": {"dateTime": "2026-12-04T15:30:00-05:00"},
    }))
    monkeypatch.setattr("app.integrations.user_calendar.requests.request", request)
    event = UserGoogleCalendar(store, "alice").get("event")
    assert event.id == "event"
    assert request.call_args.kwargs["headers"]["Authorization"] == "Bearer alice-access"
    assert request.call_args.kwargs["allow_redirects"] is False


def test_calendar_create_and_provider_failures(store, monkeypatch):
    save(store, "alice", "alice-refresh")
    monkeypatch.setattr(
        "app.auth.database_connection_store.requests.post",
        Mock(return_value=Mock(status_code=200, json=lambda: {"access_token": "alice-access"})),
    )
    request = Mock(side_effect=[
        Mock(status_code=200, json=lambda: {
            "id": "created", "summary": "Review",
            "start": {"dateTime": "2026-12-04T15:00:00-05:00"},
            "end": {"dateTime": "2026-12-04T15:30:00-05:00"},
        }),
        Mock(status_code=401),
        Mock(status_code=500),
    ])
    monkeypatch.setattr("app.integrations.user_calendar.requests.request", request)
    calendar = UserGoogleCalendar(store, "alice")
    result = calendar.create(CreateEvent(
        title="Review", start="2026-12-04T15:00:00-05:00", end="2026-12-04T15:30:00-05:00",
    ))
    assert result.id == "created"
    assert request.call_args.kwargs["json"]["summary"] == "Review"
    with pytest.raises(ProviderReauthRequired):
        calendar.get("event")
    with pytest.raises(ProviderError):
        calendar.get("event")


@pytest.mark.skipif(not os.getenv("AUTH_TEST_DATABASE_URL"), reason="requires PostgreSQL row locking")
def test_concurrent_refresh_uses_rotated_token(store, monkeypatch):
    save(store, "alice", "initial")
    observed = []

    def refresh(*args, **kwargs):
        token = kwargs["data"]["refresh_token"]
        observed.append(token)
        time.sleep(0.1)
        return Mock(status_code=200, json=lambda: {
            "access_token": "access", "refresh_token": f"{token}-next",
        })

    monkeypatch.setattr("app.auth.database_connection_store.requests.post", refresh)
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(store.refresh_calendar_access, ["alice", "alice"])) == ["access", "access"]
    assert observed == ["initial", "initial-next"]
