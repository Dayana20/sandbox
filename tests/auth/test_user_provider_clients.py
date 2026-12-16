from unittest.mock import Mock

import pytest
from cryptography.fernet import Fernet

from app.auth.connection_store import LocalConnectionStore, ProviderConnection
from app.auth.crypto import CryptoError, TokenCipher
from app.auth.errors import ProviderNotConnected, ProviderReauthRequired
from app.auth.provider_clients import user_dropbox_storage
from app.core.config import settings


@pytest.fixture
def store(monkeypatch):
    monkeypatch.setattr(settings, "token_encryption_key", Fernet.generate_key().decode())
    monkeypatch.setattr(settings, "dropbox_app_key", "app-key")
    return LocalConnectionStore()


def connection(user_id, token, status="connected"):
    return ProviderConnection(
        user_id=user_id, provider="storage", account_id="account",
        account_name="Account", scopes=("read",),
        refresh_token_encrypted=TokenCipher().encrypt(token, user_id), status=status,
    )


def test_dropbox_uses_each_users_own_credentials(store, monkeypatch):
    client = Mock()
    monkeypatch.setattr("app.auth.provider_clients.dropbox.Dropbox", client)
    store.save_connection(connection("alice", "alice-token"))
    store.save_connection(connection("bob", "bob-token"))
    user_dropbox_storage(store, "alice")
    user_dropbox_storage(store, "bob")
    assert [call.kwargs["oauth2_refresh_token"] for call in client.call_args_list] == [
        "alice-token", "bob-token",
    ]


def test_no_connection_never_uses_shared_credentials(store, monkeypatch):
    client = Mock()
    monkeypatch.setattr("app.auth.provider_clients.dropbox.Dropbox", client)
    monkeypatch.setattr(settings, "dropbox_refresh_token", "shared-token")
    with pytest.raises(ProviderNotConnected):
        user_dropbox_storage(store, "alice")
    client.assert_not_called()


def test_wrong_user_ciphertext_and_revoked_status_fail_closed(store, monkeypatch):
    client = Mock()
    monkeypatch.setattr("app.auth.provider_clients.dropbox.Dropbox", client)
    alice = connection("alice", "alice-token")
    store.save_connection(ProviderConnection(
        user_id="bob", provider="storage", account_id=alice.account_id,
        account_name=alice.account_name, scopes=alice.scopes,
        refresh_token_encrypted=alice.refresh_token_encrypted, status="connected",
    ))
    with pytest.raises(CryptoError):
        user_dropbox_storage(store, "bob")
    store.save_connection(connection("alice", "alice-token", "reauth_required"))
    with pytest.raises(ProviderReauthRequired):
        user_dropbox_storage(store, "alice")
    client.assert_not_called()
