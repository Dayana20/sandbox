"""Revoke a user Dropbox refresh token and its associated access tokens."""

import dropbox
import requests
from dropbox.exceptions import DropboxException

from app.auth.connection_store import ProviderConnection
from app.auth.crypto import TokenCipher
from app.auth.provider_disconnect import RevocationFailed


def revoke_dropbox(connection: ProviderConnection, app_key: str) -> None:
    refresh = TokenCipher().decrypt(connection.refresh_token_encrypted, connection.user_id)
    client = dropbox.Dropbox(
        oauth2_refresh_token=refresh, app_key=app_key, timeout=15,
        max_retries_on_error=0, max_retries_on_rate_limit=0,
    )
    try:
        client.auth_token_revoke()
    except (DropboxException, requests.RequestException):
        raise RevocationFailed() from None
    finally:
        client.close()
