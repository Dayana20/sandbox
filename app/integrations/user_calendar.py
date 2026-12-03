"""Calendar operations for one signed-in user, through Team 5's implementation.

team5-calendar 0.2.0 accepts Google credentials held in memory, so each user's
own connection goes through the partner implementation: no token file, no
shared account, nothing written to disk. Our connection store refreshes the
user's access token (and saves a rotated refresh token) before the service is
built; Team 5 only uses that access token for this request.

Errors are translated exactly as before, so the workflow API answers the same:
an expired or revoked grant asks the user to reconnect, a missing event is
not found, anything else is a provider error.
"""

from collections.abc import Callable
from typing import TypeVar

from calendar_contract import CalendarError, CreateEvent, ErrorCode, Event, ReplaceEvent
from google.oauth2.credentials import Credentials
from team5_calendar import create_calendar_service

from app.auth.database_connection_store import DatabaseConnectionStore
from app.auth.errors import ProviderReauthRequired
from app.errors import FileNotFoundError, ProviderError
from app.integrations.google_calendar_oauth import CALENDAR_SCOPE

T = TypeVar("T")


class UserGoogleCalendar:
    def __init__(self, store: DatabaseConnectionStore, user_id: str) -> None:
        access_token = store.refresh_calendar_access(user_id)
        # Only the access token: refreshing stays in our store, which saves rotated tokens.
        credentials = Credentials(token=access_token, scopes=[CALENDAR_SCOPE])
        self._service = create_calendar_service(credentials=credentials)

    @staticmethod
    def _call(operation: Callable[[], T]) -> T:
        try:
            return operation()
        except CalendarError as error:
            if error.code is ErrorCode.NOT_FOUND:
                raise FileNotFoundError("Calendar event not found.") from None
            # Team 5 reports a rejected or expired grant as a non-retryable "unavailable".
            if error.code is ErrorCode.PROVIDER_UNAVAILABLE and not error.retryable:
                raise ProviderReauthRequired() from None
            raise ProviderError("Calendar request failed.") from None
        except Exception:
            raise ProviderError("Calendar request failed.") from None

    def create(self, request: CreateEvent) -> Event:
        return self._call(lambda: self._service.create(request))

    def get(self, event_id: str) -> Event:
        return self._call(lambda: self._service.get(event_id))

    def replace(self, event_id: str, request: ReplaceEvent) -> Event:
        return self._call(lambda: self._service.replace(event_id, request))

    def delete(self, event_id: str) -> None:
        self._call(lambda: self._service.delete(event_id))
