"""User-scoped provider clients for authenticated workflow operations."""

import dropbox

from app.auth.connection_store import ConnectionStore
from app.auth.crypto import TokenCipher
from app.auth.errors import ProviderNotConnected, ProviderReauthRequired
from app.core.config import settings
from app.errors import StorageNotConfiguredError
from app.providers.base import DocumentStorage
from app.providers.dropbox.storage import DropboxStorage


def user_dropbox_storage(store: ConnectionStore, user_id: str) -> DocumentStorage:
    connection = store.get_connection(user_id, "storage")
    if connection is None or connection.status == "disconnected":
        raise ProviderNotConnected()
    if connection.status != "connected":
        raise ProviderReauthRequired()
    if not settings.dropbox_app_key:
        raise StorageNotConfiguredError("Dropbox application key is not configured.")
    refresh_token = TokenCipher().decrypt(connection.refresh_token_encrypted, user_id)
    client = dropbox.Dropbox(
        oauth2_refresh_token=refresh_token,
        app_key=settings.dropbox_app_key,
        timeout=15,
        max_retries_on_error=0,
        max_retries_on_rate_limit=0,
    )
    return DropboxStorage(client)
