import json
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import pytest
import requests
from cryptography.fernet import Fernet

from app.auth.connection_store import LocalConnectionStore, ProviderConnection
from app.auth.crypto import CryptoError, TokenCipher
from app.auth.errors import ProviderNotConnected, ProviderReauthRequired
from app.core.config import settings
from app.errors import InvalidRequestError, PermissionDeniedError, ProviderError
from app.integrations.user_trello import UserTrelloList
from app.workflows.review import read_issues, validate_inputs


@pytest.fixture
def store(monkeypatch):
    monkeypatch.setattr(settings, "token_encryption_key", Fernet.generate_key().decode())
    monkeypatch.setattr(settings, "trello_api_key", "app-key")
    monkeypatch.setattr(settings, "trello_app_secret", "app-secret")
    monkeypatch.setattr(settings, "trello_token", "shared-token")
    return LocalConnectionStore()


def save(store, user, expiry=None):
    payload = json.dumps({
        "token": f"{user}-token", "token_secret": f"{user}-secret",
        "expires_at": (expiry or datetime.now(UTC) + timedelta(hours=1)).isoformat(),
    })
    store.save_connection(ProviderConnection(
        user_id=user, provider="issues", account_id=user, account_name=user,
        scopes=("read",), refresh_token_encrypted=TokenCipher().encrypt(payload, user),
        status="connected",
    ))


def test_two_users_use_only_their_own_tokens_and_selected_lists(store, monkeypatch):
    save(store, "alice")
    save(store, "bob")
    oauth = Mock()
    oauth.get.return_value = Mock(status_code=200, json=lambda: [
        {"id": "card", "name": "[ATLAS] Review"},
    ])
    factory = Mock(return_value=oauth)
    monkeypatch.setattr("app.integrations.user_trello.OAuth1Session", factory)
    alice = UserTrelloList(store, "alice", "a" * 24)
    bob = UserTrelloList(store, "bob", "b" * 24)
    assert read_issues(alice, "ATLAS")["issues"] == [{"id": "card", "title": "[ATLAS] Review"}]
    assert bob.list_issues(limit=10)[0].title == "[ATLAS] Review"
    assert [call.kwargs["resource_owner_key"] for call in factory.call_args_list] == [
        "alice-token", "bob-token",
    ]
    assert [call.args[0] for call in oauth.get.call_args_list] == [
        "https://api.trello.com/1/lists/" + "a" * 24 + "/cards",
        "https://api.trello.com/1/lists/" + "b" * 24 + "/cards",
    ]
    assert all(call.kwargs["allow_redirects"] is False for call in oauth.get.call_args_list)
    assert oauth.close.call_count == 2


def test_missing_expired_and_wrong_user_never_call_trello(store, monkeypatch):
    factory = Mock()
    monkeypatch.setattr("app.integrations.user_trello.OAuth1Session", factory)
    with pytest.raises(ProviderNotConnected):
        UserTrelloList(store, "bob", "a" * 24).list_issues(limit=10)
    save(store, "alice", datetime.now(UTC) - timedelta(seconds=1))
    with pytest.raises(ProviderReauthRequired):
        UserTrelloList(store, "alice", "a" * 24).list_issues(limit=10)
    alice = store.get_connection("alice", "issues")
    store.save_connection(ProviderConnection(
        user_id="bob", provider="issues", account_id="bob", account_name="Bob",
        scopes=(), refresh_token_encrypted=alice.refresh_token_encrypted, status="connected",
    ))
    with pytest.raises(CryptoError):
        UserTrelloList(store, "bob", "a" * 24).list_issues(limit=10)
    factory.assert_not_called()


@pytest.mark.parametrize(
    "status,error",
    [(401, ProviderReauthRequired), (403, PermissionDeniedError),
     (404, InvalidRequestError), (500, ProviderError), (302, ProviderError)],
)
def test_trello_failures_are_explicit(store, monkeypatch, status, error):
    save(store, "alice")
    oauth = Mock()
    oauth.get.return_value = Mock(status_code=status)
    monkeypatch.setattr("app.integrations.user_trello.OAuth1Session", Mock(return_value=oauth))
    with pytest.raises(error):
        UserTrelloList(store, "alice", "a" * 24).list_issues(limit=10)
    oauth.close.assert_called_once()


def test_network_and_malformed_response_are_explicit(store, monkeypatch):
    save(store, "alice")
    oauth = Mock()
    monkeypatch.setattr("app.integrations.user_trello.OAuth1Session", Mock(return_value=oauth))
    oauth.get.side_effect = requests.Timeout("private detail")
    with pytest.raises(ProviderError, match="Trello list request failed"):
        UserTrelloList(store, "alice", "a" * 24).list_issues(limit=10)
    oauth.get.side_effect = None
    oauth.get.return_value = Mock(status_code=200, json=lambda: [{"name": "missing id"}])
    with pytest.raises(ProviderError, match="invalid card list"):
        UserTrelloList(store, "alice", "a" * 24).list_issues(limit=10)


def test_trello_lists_are_sorted_and_limited_locally(store, monkeypatch):
    save(store, "alice")
    oauth = Mock()
    oauth.get.return_value = Mock(status_code=200, json=lambda: [
        {"id": "a", "name": "First"}, {"id": "c", "name": "Last"},
        {"id": "b", "name": "Middle"},
    ])
    monkeypatch.setattr("app.integrations.user_trello.OAuth1Session", Mock(return_value=oauth))
    assert [issue.id for issue in UserTrelloList(store, "alice", "a" * 24).list_issues(limit=2)] == [
        "c", "b",
    ]


@pytest.mark.parametrize("bad", ["", "../secrets", "A" * 24, "a" * 25])
def test_list_selection_rejects_bad_ids(store, bad):
    with pytest.raises(InvalidRequestError):
        UserTrelloList(store, "alice", bad)
    with pytest.raises(InvalidRequestError):
        validate_inputs("review_readiness", {"project_key": "atlas", "trello_list_id": bad})


def test_list_selection_is_part_of_persisted_workflow_inputs():
    assert validate_inputs("review_readiness", {"project_key": "atlas", "trello_list_id": "a" * 24}) == {
        "project_key": "ATLAS", "trello_list_id": "a" * 24,
    }
