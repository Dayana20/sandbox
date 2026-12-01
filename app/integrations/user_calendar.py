"""Calendar operations using a single user's database-backed connection."""

from typing import Any
from urllib.parse import quote

import requests
from calendar_contract import CreateEvent, Event, ReplaceEvent
from pydantic import ValidationError

from app.auth.database_connection_store import DatabaseConnectionStore
from app.auth.errors import ProviderReauthRequired
from app.errors import FileNotFoundError, ProviderError


class UserGoogleCalendar:
    def __init__(self, store: DatabaseConnectionStore, user_id: str) -> None:
        self._access_token = store.refresh_calendar_access(user_id)

    def _request(
        self, method: str, event_id: str | None = None, body: dict[str, Any] | None = None
    ) -> Any:
        url = "https://www.googleapis.com/calendar/v3/calendars/primary/events"
        if event_id is not None:
            url += "/" + quote(event_id, safe="")
        try:
            response = requests.request(
                method, url, headers={"Authorization": f"Bearer {self._access_token}"},
                json=body, timeout=15, allow_redirects=False,
            )
        except requests.RequestException:
            raise ProviderError("Calendar request failed.") from None
        if response.status_code == 401:
            raise ProviderReauthRequired()
        if response.status_code in (404, 410):
            raise FileNotFoundError("Calendar event not found.")
        if not 200 <= response.status_code < 300:
            raise ProviderError("Calendar request failed.")
        if method == "DELETE":
            return None
        try:
            return response.json()
        except ValueError:
            raise ProviderError("Calendar returned an invalid response.") from None

    @staticmethod
    def _event(data: Any) -> Event:
        try:
            return Event(
                id=data["id"], title=data["summary"],
                start=data["start"]["dateTime"], end=data["end"]["dateTime"],
            )
        except (KeyError, TypeError, ValidationError):
            raise ProviderError("Calendar returned an invalid event.") from None

    @staticmethod
    def _body(request: CreateEvent | ReplaceEvent) -> dict[str, Any]:
        return {
            "summary": request.title,
            "start": {"dateTime": request.start},
            "end": {"dateTime": request.end},
        }

    def create(self, request: CreateEvent) -> Event:
        return self._event(self._request("POST", body=self._body(request)))

    def get(self, event_id: str) -> Event:
        return self._event(self._request("GET", event_id))

    def replace(self, event_id: str, request: ReplaceEvent) -> Event:
        return self._event(self._request("PUT", event_id, self._body(request)))

    def delete(self, event_id: str) -> None:
        self._request("DELETE", event_id)
