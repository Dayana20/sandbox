"""Read a selected Trello list as the signed-in user, through Team 4's implementation.

team-4-issue-tracker-trello 1.2.0 takes the key, token and list in its
constructor, so each request builds a provider for that user's own Trello
token and the list they picked: no shared account, and no environment
variable is read or changed. The board and list picker
(app/integrations/trello_picker.py) is not part of the issue tracker contract
and keeps using the user's OAuth1 session.

Errors are translated exactly as before, so the workflow API answers the same.
"""

import json
import re
from datetime import UTC, datetime
from ssl import SSLContext
from typing import Any
from urllib.request import HTTPRedirectHandler, Request, build_opener

from issue_tracker_contract import ErrorCode, Issue, ServiceError
from requests_oauthlib import OAuth1Session
import team_4_issue_tracker_trello.provider as _team4_provider
from team_4_issue_tracker_trello import TrelloIssueProvider

from app.auth.connection_store import ConnectionStore
from app.auth.crypto import CryptoError, TokenCipher
from app.auth.errors import ProviderNotConnected, ProviderReauthRequired
from app.core.config import settings
from app.errors import InvalidRequestError, PermissionDeniedError, ProviderError, StorageNotConfiguredError

LIST_ID = re.compile(r"^[0-9a-f]{24}$")


class _RefuseRedirects(HTTPRedirectHandler):
    """Never follow a redirect: Team 4's requests carry the user's token in a header,
    and urllib would send it on to wherever the redirect points."""

    def redirect_request(self, req: Request, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> None:
        return None  # urllib then reports the 3xx as an HTTPError, which Team 4 translates


_NO_REDIRECTS = build_opener(_RefuseRedirects)


def _urlopen_without_redirects(
    url: str | Request, data: Any = None, timeout: float | None = 30.0, *, context: SSLContext | None = None,
) -> Any:
    """urlopen's signature; Team 4 passes only a Request and a timeout. Certificates are
    verified with the default context, as urlopen does when no context is given."""
    return _NO_REDIRECTS.open(url, data, timeout)


# team-4-issue-tracker-trello 1.2.0 follows redirects (it calls urllib's urlopen), unlike
# our earlier adapter (allow_redirects=False). Until Team 4 refuses them itself (reported
# to them), its requests in this process go through an opener that refuses redirects.
_team4_provider.urlopen = _urlopen_without_redirects


def _user_trello_credentials(store: ConnectionStore, user_id: str) -> tuple[str, str]:
    """The user's own Trello token and token secret, or the reason they cannot be used."""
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
    return token, token_secret


def user_trello_client(store: ConnectionStore, user_id: str) -> OAuth1Session:
    token, token_secret = _user_trello_credentials(store, user_id)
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
        token, _ = _user_trello_credentials(self._store, self._user_id)
        provider = TrelloIssueProvider(api_key=settings.trello_api_key, token=token, list_id=self._list_id)
        try:
            return provider.list_issues(limit=limit)
        except ServiceError as error:
            status = (error.cause or "").removeprefix("provider_status=")
            if status == "401":
                raise ProviderReauthRequired() from None
            if status == "403":
                raise PermissionDeniedError("Trello denied access to the selected list.") from None
            if status == "404":
                raise InvalidRequestError("Trello list was not found or is inaccessible.") from None
            if error.code is ErrorCode.SERVICE_NOT_CONFIGURED:
                raise StorageNotConfiguredError("Trello OAuth is not configured.") from None
            raise ProviderError("Trello list request failed.") from None
