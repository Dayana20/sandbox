import os
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

import pytest
from calendar_contract import CalendarError, CreateEvent, ErrorCode, Event
from cryptography.fernet import Fernet
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.auth.connection_store import ProviderConnection
from app.auth.crypto import TokenCipher
from app.auth.database_connection_store import DatabaseConnectionStore
from app.auth.errors import ProviderNotConnected, ProviderReauthRequired
from app.core.config import settings
from app.db.models import Base, User
from app.errors import FileNotFoundError, ProviderError
from app.integrations.google_calendar_oauth import CALENDAR_SCOPE
from app.integrations.user_calendar import UserGoogleCalendar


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


class FakeTeam5Service:
    """Stands in for the service team5_calendar.create_calendar_service returns."""

    def __init__(self, credentials, failure=None):
        self.credentials = credentials
        self.failure = failure
        self.calls = []

    def _answer(self, name, *args):
        self.calls.append((name, *args))
        if self.failure is not None:
            raise self.failure
        return Event(id="event", title="Meeting",
                     start="2026-12-04T15:00:00-05:00", end="2026-12-04T15:30:00-05:00")

    def create(self, request):
        return self._answer("create", request)

    def get(self, event_id):
        return self._answer("get", event_id)

    def replace(self, event_id, request):
        return self._answer("replace", event_id, request)

    def delete(self, event_id):
        self._answer("delete", event_id)


def team5(monkeypatch, failure=None):
    built = []

    def create_calendar_service(*, credentials=None, token_file=None):
        assert token_file is None, "a user's token must never be written to a file"
        built.append(FakeTeam5Service(credentials, failure))
        return built[-1]

    monkeypatch.setattr("app.integrations.user_calendar.create_calendar_service", create_calendar_service)
    return built


def refreshes_to(monkeypatch, tokens):
    answers = iter(tokens)
    monkeypatch.setattr(
        "app.auth.database_connection_store.requests.post",
        Mock(side_effect=lambda *a, **k: Mock(status_code=200, json=lambda token=next(answers): {"access_token": token})),
    )


def test_each_user_gets_team5s_service_with_their_own_refreshed_token(store, monkeypatch):
    save(store, "alice", "alice-refresh")
    save(store, "bob", "bob-refresh")
    refreshes_to(monkeypatch, ["alice-access", "bob-access"])
    built = team5(monkeypatch)

    assert UserGoogleCalendar(store, "alice").get("event").id == "event"
    UserGoogleCalendar(store, "bob").create(CreateEvent(
        title="Review", start="2026-12-04T15:00:00-05:00", end="2026-12-04T15:30:00-05:00",
    ))

    assert [service.credentials.token for service in built] == ["alice-access", "bob-access"]
    assert all(service.credentials.scopes == [CALENDAR_SCOPE] for service in built)
    # Refreshing stays in our store, which saves rotated tokens; Team 5 gets no refresh token.
    assert all(service.credentials.refresh_token is None for service in built)
    assert [service.calls[0][0] for service in built] == ["get", "create"]


@pytest.mark.parametrize("failure,error", [
    (CalendarError(ErrorCode.NOT_FOUND, "gone", retryable=False), FileNotFoundError),
    (CalendarError(ErrorCode.PROVIDER_UNAVAILABLE, "grant rejected", retryable=False), ProviderReauthRequired),
    (CalendarError(ErrorCode.PROVIDER_UNAVAILABLE, "try later", retryable=True), ProviderError),
    (CalendarError(ErrorCode.ACCESS_DENIED, "denied", retryable=False), ProviderError),
    (RuntimeError("private detail"), ProviderError),
])
def test_team5_failures_answer_as_before(store, monkeypatch, failure, error):
    save(store, "alice", "alice-refresh")
    refreshes_to(monkeypatch, ["alice-access"])
    team5(monkeypatch, failure)
    with pytest.raises(error) as raised:
        UserGoogleCalendar(store, "alice").get("event")
    assert "private detail" not in str(raised.value)


def test_team5_accepts_the_credentials_we_build():
    """The real Team 5 authorization check passes for our credentials without a network call."""
    from google.oauth2.credentials import Credentials
    from team5_calendar import create_calendar_service
    from team5_calendar.authorization import CredentialsAuthorization

    credentials = Credentials(token="alice-access", scopes=[CALENDAR_SCOPE])
    assert CredentialsAuthorization(credentials).load() is credentials
    service = create_calendar_service(credentials=credentials)
    assert all(callable(getattr(service, name)) for name in ("create", "get", "replace", "delete"))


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
