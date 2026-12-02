"""Read a selected Trello list using the signed-in user's OAuth connection."""

import json
import re
from datetime import UTC, datetime
from typing import Any

import requests
from issue_tracker_contract import Issue
from pydantic import ValidationError
from requests_oauthlib import OAuth1Session

from app.auth.connection_store import ConnectionStore
from app.auth.crypto import CryptoError, TokenCipher
from app.auth.errors import ProviderNotConnected, ProviderReauthRequired
from app.core.config import settings
from app.errors import InvalidRequestError, PermissionDeniedError, ProviderError, StorageNotConfiguredError

LIST_ID = re.compile(r"^[0-9a-f]{24}$")


def user_trello_client(store: ConnectionStore, user_id: str) -> OAuth1Session:
    connection = store.get_connection(user_id, "issues")
    if connection is None or connection.status == "disconnected":
        raise ProviderNotConnected()
    if connection.status != "connected":
        raise ProviderReauthRequired()
    if not settings.trello_api_key or not settings.trello_app_secret:
        raise StorageNotConfiguredError("Trello OAuth is not configured.")
    try:
        credentials = json.loads(TokenCipher().decrypt(connection.refresh_token_encrypted, user_id))
        token = credentials["token"]
        token_secret = credentials["token_secret"]
        expiry = datetime.fromisoformat(credentials["expires_at"])
        if (
            not isinstance(token, str) or not token
            or not isinstance(token_secret, str) or not token_secret
            or expiry.tzinfo is None
        ):
            raise ValueError("Invalid credentials")
    except (ValueError, KeyError, TypeError):
        raise CryptoError("Trello credentials could not be read.") from None
    if expiry <= datetime.now(UTC):
        raise ProviderReauthRequired()

    return OAuth1Session(
        client_key=settings.trello_api_key, client_secret=settings.trello_app_secret,
        resource_owner_key=token, resource_owner_secret=token_secret,
    )


class UserTrelloList:
    def __init__(self, store: ConnectionStore, user_id: str, list_id: str) -> None:
        if not LIST_ID.fullmatch(list_id):
            raise InvalidRequestError("Select a valid Trello list ID.")
        self._store = store
        self._user_id = user_id
        self._list_id = list_id

    def list_issues(self, *, limit: int) -> list[Issue]:
        oauth = user_trello_client(self._store, self._user_id)
        try:
            response = oauth.get(
                f"https://api.trello.com/1/lists/{self._list_id}/cards",
                params={"filter": "open", "fields": "id,name"},
                timeout=15, allow_redirects=False,
            )
        except requests.RequestException:
            raise ProviderError("Trello list request failed.") from None
        finally:
            oauth.close()
        if response.status_code == 401:
            raise ProviderReauthRequired()
        if response.status_code == 403:
            raise PermissionDeniedError("Trello denied access to the selected list.")
        if response.status_code == 404:
            raise InvalidRequestError("Trello list was not found or is inaccessible.")
        if response.status_code != 200:
            raise ProviderError("Trello list request failed.")
        try:
            cards: Any = response.json()
            if not isinstance(cards, list):
                raise ValueError("Invalid card list")
            issues = [Issue(id=card["id"], title=card["name"]) for card in cards]
            issues.sort(key=lambda issue: issue.id, reverse=True)
            return issues[:limit]
        except (ValueError, TypeError, KeyError, ValidationError):
            raise ProviderError("Trello returned an invalid card list.") from None
